"""
KRX 상장 스냅샷 기반으로 stocks 테이블 재구성 + DART 관련 테이블 초기화.

기존 corp_code / fscl_month / is_financial / is_excluded 보존.
krx_listing_snapshots에 없는 ticker는 stocks에서 제거.
스팩·ETF·리츠 등 제외 패턴은 universe_loader._is_excluded() 재사용.

⚠️ **파괴적이다** — financials·financials_pit·disclosures·universe_gate_pit 등 재무 테이블을 TRUNCATE 하고
stocks 를 비운 뒤 krx_listing_snapshots 에 있는 종목만 다시 넣는다. 스냅샷 이후 상장 종목은 지워진다
(2026-05 0011T0 이 이 방식으로 수집 대상에서 빠진 것으로 추정 — DECISIONS.md 2026-12-17).
일별 종목 갱신은 `ingest.stock_master_ingest`(추가만)를 쓴다. 크론·다른 스크립트에서 호출하지 않는다.

`[가드 2026-12-17 사용자 승인]` 실제 실행은 `--i-understand-this-wipes-financials` 플래그 **와**
대화형 터미널에서 확인 문구 입력이 모두 있어야 한다. 하나라도 없으면 DB 에 접속하기 전에 종료한다.
`--dry-run` 은 DB 를 바꾸지 않으므로 가드 없이 실행된다.

실행:
    python -m scripts.rebuild_stocks_from_krx --dry-run   # DB 변경 없이 통계만 출력
    python -m scripts.rebuild_stocks_from_krx --i-understand-this-wipes-financials   # 확인 문구 입력 요구
"""
import argparse
import logging
import sys

from ingest.connection import db_conn
from ingest.logging_config import configure_logging

# 이름 제외 규칙은 일별 증분(ingest.stock_master_ingest)과 한 곳에서 정의한다 (재선언 금지).
from ingest.stock_master_ingest import EXCLUDE_NAME_PATTERNS  # noqa: E402,F401
from ingest.stock_master_ingest import is_excluded_name as _is_excluded  # noqa: E402

configure_logging('rebuild_stocks.log')
log = logging.getLogger(__name__)

# 초기화 대상 테이블 순서 (FK 의존성 고려)
_TRUNCATE_ORDER = [
    'financials_pit',
    'financials',
    'disclosures',
    'classification_history',
    'validation_log',
    'universe_gate_pit',
    'rim_input_status',
    'ingest_status',
]


def _load_krx_tickers(conn) -> dict[str, dict]:
    """
    krx_listing_snapshots 전체에서 ticker별 집계.
    company_name·market은 가장 최신 snapshot_date 기준.
    반환: {ticker: {'company_name': str, 'market': str, 'snapshot_count': int}}
    """
    cur = conn.cursor()
    cur.execute("""
        SELECT DISTINCT ON (ticker)
            TRIM(ticker)  AS ticker,
            company_name,
            market,
            COUNT(*) OVER (PARTITION BY ticker) AS snapshot_count
        FROM krx_listing_snapshots
        ORDER BY ticker, snapshot_date DESC
    """)
    result = {}
    for ticker, company_name, market, cnt in cur.fetchall():
        result[ticker] = {
            'company_name': company_name or '',
            'market':       market or '',
            'snapshot_count': int(cnt),
        }
    log.info(f'KRX 스냅샷 고유 ticker 수: {len(result)}')
    return result


def _load_existing_stocks(conn) -> dict[str, tuple]:
    """기존 stocks 테이블에서 보존할 필드 로드."""
    cur = conn.cursor()
    cur.execute("""
        SELECT ticker, corp_name, corp_code, fscl_month,
               is_financial, is_excluded, exclude_reason
        FROM stocks
    """)
    return {row[0]: row for row in cur.fetchall()}


def rebuild_stocks(dry_run: bool = False) -> None:
    with db_conn() as conn:
        cur = conn.cursor()

        # 1. KRX 스냅샷 ticker 집계
        krx_tickers = _load_krx_tickers(conn)

        # 2. 기존 stocks 필드 보존용 로드
        existing = _load_existing_stocks(conn)
        log.info(f'기존 stocks 행 수: {len(existing)}')

        # 3. 재삽입 행 구성
        upsert_rows = []
        excluded_count = 0
        for ticker, info in krx_tickers.items():
            raw_name  = info['company_name']
            market    = info['market']
            prev      = existing.get(ticker)

            # corp_name: KRX 최신 이름 우선, 없으면 기존, 없으면 ticker
            corp_name = raw_name.strip() or (prev[1] if prev else '') or ticker

            # 보존 필드
            corp_code    = prev[2]    if prev else None
            fscl_month   = prev[3]    if prev else None
            is_financial = prev[4]    if prev else False

            # 제외 판정: 기존 is_excluded=TRUE 우선, 이름 패턴 추가
            name_excl, name_reason = _is_excluded(corp_name)
            if prev and prev[5]:
                is_excluded_final = True
                exclude_reason    = prev[6] or name_reason
            elif name_excl:
                is_excluded_final = True
                exclude_reason    = name_reason
            else:
                is_excluded_final = False
                exclude_reason    = None

            if is_excluded_final:
                excluded_count += 1

            upsert_rows.append((
                ticker, corp_name, corp_code, market,
                fscl_month, is_financial, is_excluded_final, exclude_reason,
            ))

        krx_set    = set(krx_tickers.keys())
        removed    = [t for t in existing if t not in krx_set]

        if dry_run:
            log.info(f'[DRY-RUN] stocks 재삽입 예정: {len(upsert_rows)}개')
            log.info(f'[DRY-RUN] 제외(스팩/ETF 등): {excluded_count}개')
            log.info(f'[DRY-RUN] KRX 미등장으로 제거 예정: {len(removed)}개')
            if removed[:20]:
                log.info(f'[DRY-RUN] 제거 예시: {removed[:20]}')
            return

        # 4. 초기화 (FK 의존 순서)
        log.info('DART 관련 테이블 초기화 시작')
        for table in _TRUNCATE_ORDER:
            cur.execute(f'TRUNCATE TABLE {table}')
            log.info(f'  TRUNCATE {table}')

        # stocks CASCADE (financials 등 이미 비워졌으므로 안전)
        cur.execute('TRUNCATE TABLE stocks CASCADE')
        log.info('  TRUNCATE stocks CASCADE')

        # 5. stocks 재삽입
        cur.executemany(
            """
            INSERT INTO stocks
                (ticker, corp_name, corp_code, market,
                 fscl_month, is_financial, is_excluded, exclude_reason, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now())
            """,
            upsert_rows,
        )
        log.info(f'stocks 재삽입 완료: {len(upsert_rows)}개 (제외: {excluded_count}개)')

        # 6. ingest_status pending 삽입 (is_excluded 여부 관계없이 등록)
        cur.executemany(
            """
            INSERT INTO ingest_status (ticker, status)
            VALUES (%s, 'pending')
            ON CONFLICT (ticker) DO UPDATE SET
                status       = 'pending',
                last_attempt = NULL,
                error_msg    = NULL,
                call_count   = 0
            """,
            [(ticker,) for ticker in krx_tickers],
        )
        log.info(f'ingest_status pending 리셋: {len(krx_tickers)}개')

        log.info(f'KRX 미등장으로 제거된 기존 ticker: {len(removed)}개')
        if removed[:20]:
            log.info(f'제거 예시: {removed[:20]}')


def main() -> None:
    parser = argparse.ArgumentParser(
        description='KRX 스냅샷 기반 stocks 재구성 + DART 테이블 초기화'
    )
    parser.add_argument('--dry-run', action='store_true',
                        help='DB 변경 없이 통계만 출력')
    parser.add_argument('--i-understand-this-wipes-financials', dest='wipe_ok', action='store_true',
                        help='재무 테이블 TRUNCATE + stocks 재구성을 이해했다는 명시 (대화형 확인도 필요)')
    args = parser.parse_args()
    if not args.dry_run:
        confirm_destructive(args.wipe_ok)
    rebuild_stocks(dry_run=args.dry_run)


CONFIRM_PHRASE = 'WIPE FINANCIALS'


def confirm_destructive(flag: bool, stdin=None, out=None) -> None:
    """파괴적 실행 가드. 플래그와 대화형 확인 문구가 모두 있어야 반환한다. 아니면 SystemExit(2).

    DB 접속 전에 호출된다 — 비대화형(크론·파이프·nohup)에서는 플래그가 있어도 진행하지 않는다.
    """
    stdin = stdin or sys.stdin
    out = out or sys.stderr
    if not flag:
        print('거부: 이 스크립트는 재무 테이블을 TRUNCATE 하고 stocks 를 재구성한다. '
              '--i-understand-this-wipes-financials 를 명시하라 (통계만은 --dry-run).', file=out)
        raise SystemExit(2)
    if not stdin.isatty():
        print('거부: 대화형 터미널이 아니다 — 확인 문구를 받을 수 없어 진행하지 않는다.', file=out)
        raise SystemExit(2)
    print(f'재무 테이블 {", ".join(_TRUNCATE_ORDER)} 과 stocks 를 비운다. 진행하려면 "{CONFIRM_PHRASE}" 를 입력:',
          file=out, flush=True)
    if stdin.readline().strip() != CONFIRM_PHRASE:
        print('거부: 확인 문구 불일치.', file=out)
        raise SystemExit(2)


if __name__ == '__main__':
    main()
