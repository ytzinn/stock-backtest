"""
DART XBRL 기반 역사적 원본 재무값 소급 수집.

정정공시가 있는 (ticker, year, report_type)를 대상으로:
  1. disclosures에서 원본(비정정) rcept_no 조회
  2. DART fnlttXbrl.xml로 원본 XBRL ZIP 다운로드
  3. xbrl_mapper.parse_xbrl_zip()로 값 추출
  4. DB 기준 단위 스케일 자동 감지 (auto_scale)
  5. financials.original_amount UPDATE (IS NULL 행만, 기존값 덮어쓰지 않음)
     `[2026-12-17]` rewrite_reason='pit_reclassify' 필수, 쓰기마다 original_amount_log 기록.
     해석 오류 판정 칸 재추출(부록 B.3-4)은 process_one(only_cells=...) 로만.

amendment_checker.py와 역할 분리:
  - amendment_checker: 2026-05 이후 신규 정정 감지 → original_amount 보전
  - xbrl_historical_ingest: 2026-05 이전 역사적 정정의 원본값 소급 수집

실행:
    python -m ingest.xbrl_historical_ingest --rewrite-reason pit_reclassify              # 정정 있는 전체 키
    python -m ingest.xbrl_historical_ingest --rewrite-reason pit_reclassify --limit 200  # 200건 제한 (기본값)
    python -m ingest.xbrl_historical_ingest --ticker 330350 --year 2020
    python -m ingest.xbrl_historical_ingest --migrate    # v8 마이그레이션 먼저 적용
    python -m ingest.xbrl_historical_ingest --dry-run    # 대상 목록만 출력
"""
import argparse
import io
import logging
import os
import time
from pathlib import Path
from typing import Optional

import requests
from dotenv import load_dotenv

from ingest.connection import db_conn
from ingest.dart_ingest import DART_BASE, REPRT_CODE, DartAPI, QuotaExceededError
from ingest.fin_rewrite import REWRITE_REASONS, check_rewrite
from ingest.logging_config import configure_logging
from ingest.xbrl_mapper import auto_scale, parse_xbrl_zip, reconcile_rounding

load_dotenv()
configure_logging('xbrl_historical.log')
log = logging.getLogger(__name__)


# ── 스키마 마이그레이션 ────────────────────────────────────────────────────────

def apply_migration(cur) -> None:
    """v8_xbrl_original.sql 적용 (IF NOT EXISTS 이므로 중복 적용 안전)."""
    sql_path = Path(__file__).parent / 'migrations' / 'v8_xbrl_original.sql'
    if not sql_path.exists():
        log.error(f'마이그레이션 파일 없음: {sql_path}')
        raise FileNotFoundError(sql_path)
    sql = sql_path.read_text(encoding='utf-8')
    cur.execute(sql)
    log.info('v8_xbrl_original 마이그레이션 적용 완료')


def check_migration(cur) -> bool:
    """financials 테이블에 original_amount 컬럼이 있으면 True."""
    cur.execute("""
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'financials' AND column_name = 'original_amount'
    """)
    return cur.fetchone() is not None


def check_is_amendment_col(cur) -> bool:
    """disclosures 테이블에 is_amendment 컬럼이 있으면 True."""
    cur.execute("""
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'disclosures' AND column_name = 'is_amendment'
    """)
    return cur.fetchone() is not None


# ── 대상 종목 탐색 ─────────────────────────────────────────────────────────────

REPORT_TYPES = ('FY', 'H1', 'Q1', 'Q3')

# 원본 후보에서 뺄 공시: 정정(is_amendment) · 제출기한 연장신고서(재무제표 없음)
_ORIG_SQL = "NOT COALESCE(is_amendment, FALSE) AND COALESCE(report_nm, '') NOT LIKE '%%연장신고서%%'"
_AMEND_SQL = "COALESCE(is_amendment, FALSE) AND COALESCE(report_nm, '') NOT LIKE '%%연장신고서%%'"


def find_targets(cur, report_types: tuple[str, ...] = REPORT_TYPES) -> list[tuple[str, int, str]]:
    """
    정정공시 있고 original_amount 미채워진 (ticker, year, report_type) 목록 반환.
    amendment lag(일수) 내림차순 정렬 — 실제 오류 수정 가능성 높은 순 (tie-break: 키).

    `[2026-12-17]` 설계서 v1 §3.4: 4개 보고서 전부, 분류 기준 = 재분류 후 `disclosures.year`,
    정정 판정 = is_amendment (종전 report_nm LIKE '%정정%' 는 [첨부추가] 를 원본으로,
    is_amendment 미기록 행을 정정 없음으로 봤다).
    """
    cur.execute(f"""
        SELECT
            d.ticker,
            d.year,
            d.report_type,
            MIN(d.rcept_dt) FILTER (WHERE {_ORIG_SQL})  AS orig_dt,
            MAX(d.rcept_dt) FILTER (WHERE {_AMEND_SQL}) AS amend_dt
        FROM disclosures d
        WHERE d.year IS NOT NULL
          AND d.report_type = ANY(%s)
        GROUP BY d.ticker, d.year, d.report_type
        HAVING
            COUNT(*) FILTER (WHERE {_AMEND_SQL}) > 0
            AND COUNT(*) FILTER (WHERE {_ORIG_SQL})  > 0
            AND EXISTS (
                SELECT 1 FROM financials f
                WHERE f.ticker      = d.ticker
                  AND f.year        = d.year
                  AND f.report_type = d.report_type
                  AND f.original_amount IS NULL
            )
        ORDER BY
            (MAX(d.rcept_dt) FILTER (WHERE {_AMEND_SQL})
             - MIN(d.rcept_dt) FILTER (WHERE {_ORIG_SQL})) DESC NULLS LAST,
            d.ticker, d.year, d.report_type
    """, (list(report_types),))
    rows = cur.fetchall()
    log.info(f'find_targets: {len(rows)}개 대상 (정정공시 있고 original_amount 미채움)')
    return [(r[0], r[1], r[2]) for r in rows]


def get_original_rcept_no(cur, ticker: str, year: int, report_type: str) -> Optional[str]:
    """
    해당 (ticker, year, report_type)의 원본(비정정) rcept_no 중 가장 이른 것 반환.
    정정(is_amendment)·기한연장신고서(재무제표 없음)는 제외. tie-break = rcept_no.
    [첨부추가] 는 원본이다 (접수번호가 원 보고서 자체 — 설계서 v1 부록 A.2).
    """
    cur.execute(f"""
        SELECT rcept_no
        FROM disclosures
        WHERE ticker = %s AND year = %s AND report_type = %s
          AND {_ORIG_SQL}
        ORDER BY rcept_dt ASC, rcept_no ASC
        LIMIT 1
    """, (ticker, year, report_type))
    row = cur.fetchone()
    return row[0] if row else None


# ── XBRL 다운로드 ──────────────────────────────────────────────────────────────

def download_xbrl(session: requests.Session, api_key: str,
                  rcept_no: str, reprt_code: str) -> Optional[bytes]:
    """
    DART fnlttXbrl.xml (DS003) — 재무제표 원본 XBRL ZIP.
    성공: ZIP bytes. XBRL 없음 / 오류: None.
    """
    try:
        resp = session.get(
            f'{DART_BASE}/fnlttXbrl.xml',
            params={
                'rcept_no':   rcept_no,
                'reprt_code': reprt_code,
                'crtfc_key':  api_key,
            },
            timeout=90,
        )
        resp.raise_for_status()
    except Exception as e:
        log.warning(f'download_xbrl {rcept_no}: HTTP 오류 — {e}')
        return None

    ct = resp.headers.get('Content-Type', '')
    if 'json' in ct:
        try:
            data = resp.json()
            status = data.get('status', '')
            if status == '020':
                raise QuotaExceededError('DART 일일 쿼터 초과 (020)')
            log.warning(f'download_xbrl {rcept_no}: API 오류 status={status}')
        except QuotaExceededError:
            raise
        except Exception:
            pass
        return None

    if not resp.content:
        log.debug(f'download_xbrl {rcept_no}: 빈 응답')
        return None

    # ZIP magic bytes 확인 (PK\x03\x04) — PDF/HTML 응답 필터링
    if resp.content[:4] != b'PK\x03\x04':
        log.debug(f'download_xbrl {rcept_no}: ZIP 아님 (XBRL 미제공 구형 공시)')
        return None

    return resp.content


# ── DB 금액 조회 ───────────────────────────────────────────────────────────────

def load_db_amounts(cur, ticker: str, year: int, report_type: str,
) -> dict[tuple[str, str], float]:
    """
    financials 테이블에서 current-period 금액 로드.
    반환: {(account_nm, fs_div): amount}
    """
    cur.execute("""
        SELECT account_nm, fs_div, amount
        FROM financials
        WHERE ticker = %s AND year = %s AND report_type = %s
          AND amount IS NOT NULL
    """, (ticker, year, report_type))
    return {(r[0], r[1]): float(r[2]) for r in cur.fetchall() if r[2] is not None}


# ── DB 업데이트 ────────────────────────────────────────────────────────────────

def update_original_amounts(
    cur,
    ticker: str,
    year: int,
    report_type: str,
    entries: list,
    db_amounts: dict[tuple[str, str], float],
    scale: int,
    rcept_no: str,
    *,
    rewrite_reason: str,
    exclude_accounts: frozenset = frozenset(),
    only_cells: Optional[set] = None,
) -> int:
    """
    financials.original_amount 기록. 당기(current) 값만.

    - 기본(only_cells=None): original_amount IS NULL 칸만 채운다 (보존 원칙, mode='fill').
    - only_cells={(fs_div, account_nm), ...}: 그 칸만 **다시 쓴다** (mode='reextract') —
      부록 B.3-4, 해석 오류로 판정된 칸 전용. 다른 칸은 건드리지 않는다.
    - exclude_accounts: 해석기 검증(§3.4 선행 조건) 일치율 미달 계정 — 쓰지 않는다
      (원본 미상 = 노출 창 제외로 남는다).
    - 반올림: XBRL decimals 정밀도 안에서 저장값과 같으면 저장값을 쓴다 (reconcile_rounding).
    모든 쓰기는 original_amount_log 에 한 행씩 남긴다. 반환: 바뀐 행 수.
    """
    check_rewrite('update_original_amounts', rewrite_reason)
    mode = 'fill' if only_cells is None else 'reextract'
    updated = 0
    for e in entries:
        if e.period_type != 'current':
            continue  # 전기(prior) 값은 저장하지 않음
        if e.account_nm in exclude_accounts:
            continue
        cell = (e.fs_div, e.account_nm)
        if only_cells is not None and cell not in only_cells:
            continue
        xbrl_value = e.amount / scale
        value, reconciled = reconcile_rounding(
            xbrl_value, e.decimals, db_amounts.get((e.account_nm, e.fs_div)), scale)
        null_only = 'AND original_amount IS NULL' if only_cells is None else ''
        cur.execute(f"""
            SELECT id, original_amount FROM financials
            WHERE ticker = %s AND year = %s AND report_type = %s
              AND fs_div = %s AND account_nm = %s {null_only}
        """, (ticker, year, report_type, e.fs_div, e.account_nm))
        rows = cur.fetchall()
        for row_id, before in rows:
            cur.execute("UPDATE financials SET original_amount = %s WHERE id = %s",
                        (value, row_id))
            cur.execute("""
                INSERT INTO original_amount_log
                    (ticker, year, report_type, fs_div, account_nm, rcept_no, xbrl_local,
                     decimals, xbrl_value, before_value, after_value, reconciled, mode, reason)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (ticker, year, report_type, e.fs_div, e.account_nm, rcept_no, e.xbrl_local,
                  e.decimals, xbrl_value, before, value, reconciled, mode, rewrite_reason))
        updated += len(rows)
    return updated


# ── 단일 대상 처리 ─────────────────────────────────────────────────────────────

def process_one(
    dart: DartAPI,
    ticker: str,
    year: int,
    report_type: str,
    dry_run: bool = False,
    *,
    rewrite_reason: str,
    exclude_accounts: frozenset = frozenset(),
    only_cells: Optional[set] = None,
    rcept_no: Optional[str] = None,
) -> dict:
    """
    단일 (ticker, year, report_type) 처리.
    rcept_no: 지정하면 그 접수번호의 XBRL 을 쓴다 (기본: 기간 키의 최초 비정정 공시).
    반환: {'status': 'ok'|'no_rcept'|'no_xbrl'|'no_entries'|'no_db'|'dry_run', 'updated': int}
    """
    check_rewrite('process_one', rewrite_reason)
    with db_conn() as conn:
        cur = conn.cursor()

        orig_rcept = rcept_no or get_original_rcept_no(cur, ticker, year, report_type)
        if not orig_rcept:
            log.warning(f'{ticker} {year} {report_type}: 원본 rcept_no 없음')
            return {'status': 'no_rcept', 'updated': 0}

        db_amounts = load_db_amounts(cur, ticker, year, report_type)
        if not db_amounts:
            log.warning(f'{ticker} {year} {report_type}: financials 행 없음')
            return {'status': 'no_db', 'updated': 0}

    reprt_code = REPRT_CODE[report_type]
    zip_bytes = download_xbrl(dart.session, dart.api_key, orig_rcept, reprt_code)
    if zip_bytes is None:
        log.debug(f'{ticker} {year} {report_type}: XBRL 없음 ({orig_rcept})')
        return {'status': 'no_xbrl', 'updated': 0}

    entries = parse_xbrl_zip(zip_bytes, report_type=report_type)
    if not entries:
        log.debug(f'{ticker} {year} {report_type}: XBRL 파싱 결과 없음')
        return {'status': 'no_entries', 'updated': 0}

    scale = auto_scale(entries, db_amounts)
    if scale != 1:
        log.debug(f'{ticker} {year} {report_type}: 단위 스케일 ÷{scale:,}')

    if dry_run:
        matched = sum(
            1 for e in entries if e.period_type == 'current' and (e.account_nm, e.fs_div) in db_amounts
        )
        log.info(f'[dry-run] {ticker} {year} {report_type}: {len(entries)}개 추출, DB 매칭 {matched}개')
        return {'status': 'dry_run', 'updated': 0}

    with db_conn() as conn:
        cur = conn.cursor()
        updated = update_original_amounts(
            cur, ticker, year, report_type, entries, db_amounts, scale, orig_rcept,
            rewrite_reason=rewrite_reason, exclude_accounts=exclude_accounts,
            only_cells=only_cells)

    log.info(f'{ticker} {year} {report_type}: original_amount {updated}개 저장 (scale=÷{scale:,}, rcept={orig_rcept})')
    return {'status': 'ok', 'updated': updated}


# ── 메인 ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description='XBRL 기반 원본 재무값 소급 수집')
    parser.add_argument('--migrate',  action='store_true', help='v8 마이그레이션 먼저 적용')
    parser.add_argument('--dry-run',  action='store_true', help='대상 조회만, DB 변경 없음')
    parser.add_argument('--limit',    type=int, default=200, help='최대 처리 건수 (0=전체, 기본 200)')
    parser.add_argument('--ticker',   help='단일 종목 티커')
    parser.add_argument('--year',     type=int, help='단일 연도 (--ticker와 함께 사용)')
    parser.add_argument('--report-type', default='FY', help='보고서 유형 (기본 FY)')
    parser.add_argument('--rewrite-reason', choices=sorted(REWRITE_REASONS),
                        help='original_amount 기록 사유 (실행 시 필수, ingest.fin_rewrite)')
    parser.add_argument('--exclude-accounts', default='',
                        help='쉼표 구분 — 해석기 검증 일치율 미달 계정 (§3.4 선행 조건)')
    args = parser.parse_args()
    if not args.dry_run and not args.rewrite_reason:
        parser.error('--rewrite-reason 필요 (financials.original_amount 를 쓴다)')
    exclude = frozenset(a for a in args.exclude_accounts.split(',') if a)

    with db_conn() as conn:
        cur = conn.cursor()

        if args.migrate:
            apply_migration(cur)
            conn.commit()

        if not check_migration(cur):
            log.error('original_amount 컬럼 없음 — --migrate 먼저 실행하세요')
            return

        if not check_is_amendment_col(cur):
            log.error('disclosures.is_amendment 컬럼 없음 — v8 마이그레이션 먼저')
            return

        if args.ticker:
            targets = [(args.ticker, args.year or 2022, args.report_type)]
        else:
            targets = find_targets(cur)

    if args.dry_run:
        print(f'대상: {len(targets)}개')
        for ticker, year, report_type in targets[:50]:
            print(f'  {ticker}  {year}  {report_type}')
        if len(targets) > 50:
            print(f'  ... ({len(targets) - 50}개 추가)')
        return

    if args.limit and not args.ticker:
        targets = targets[: args.limit]

    dart = DartAPI()
    stats = {'ok': 0, 'no_rcept': 0, 'no_xbrl': 0, 'no_entries': 0, 'no_db': 0, 'error': 0}
    total_updated = 0

    for i, (ticker, year, report_type) in enumerate(targets, 1):
        log.info(f'[{i}/{len(targets)}] {ticker} {year} {report_type}')
        try:
            result = process_one(dart, ticker, year, report_type, dry_run=False,
                                 rewrite_reason=args.rewrite_reason, exclude_accounts=exclude)
            stats[result['status']] = stats.get(result['status'], 0) + 1
            total_updated += result['updated']
        except QuotaExceededError:
            log.error('DART 일일 쿼터 초과 — 배치 중단')
            break
        except Exception as e:
            log.error(f'{ticker} {year} {report_type} 처리 실패: {e}')
            stats['error'] += 1

        time.sleep(0.5)  # DART API 일일 한도 (dart-watcher 공유, 실측 ~36,000~40,000콜/일 — CLAUDE.md 참조)

    log.info(
        f'완료: original_amount {total_updated}개 저장 | '
        f'ok={stats["ok"]} no_rcept={stats["no_rcept"]} no_xbrl={stats["no_xbrl"]} '
        f'no_entries={stats["no_entries"]} error={stats["error"]} / 처리={len(targets)}'
    )


if __name__ == '__main__':
    main()
