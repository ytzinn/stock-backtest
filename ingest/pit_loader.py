"""
financials + disclosures → financials_pit (Point-in-Time) 변환.

실행:
    python -m ingest.pit_loader
    python -m ingest.pit_loader --ticker 005930
"""
import argparse
import logging
from datetime import date

from ingest.connection import db_conn
from ingest.fin_rewrite import REWRITE_REASONS, check_rewrite
from ingest.logging_config import configure_logging

configure_logging('pit.log')
log = logging.getLogger(__name__)

# 법정 제출 마감일 + 5일 fallback
FALLBACK_OFFSET = {
    'FY': (1,  4,  5),   # year+1, 4월 5일
    'H1': (0,  8, 19),   # year,   8월 19일
    'Q1': (0,  5, 20),   # year,   5월 20일
    'Q3': (0, 11, 19),   # year,   11월 19일
}


# 제출기한 연장신고서(`사업보고서제출기한연장신고서 (2023.12)` 등)는 재무제표가 없는 공시다.
# 같은 기간 키로 분류되므로 MIN(rcept_dt) 에 들어가면 실제 보고서보다 **이른** 날이
# available_from 이 된다(룩어헤드). 그 정정(`[기재정정]…연장신고서`)이 amendment_from 을
# 만드는 것도 막는다. `[2026-12-17]` 운영 DB: FY 287·H1 12·Q3 1행. report_nm NULL 은 남긴다.
NOT_EXTENSION_SQL = "COALESCE(report_nm, '') NOT LIKE '%%연장신고서%%'"


def resolve_dates(cur, ticker: str, year: int,
                  report_type: str) -> tuple[date, 'date | None', bool]:
    """
    원본 공시일, 정정 공시일, fallback 여부 반환.
      available_from  = MIN(rcept_dt) — 데이터 최초 공개일 (룩어헤드 기준)
      amendment_from  = **정정공시(is_amendment=TRUE) 중 MAX(rcept_dt)**, 단 최초 공개일보다
                        뒤일 때만. 정정이 없으면 None.
      fallback_used   = True if disclosures 없어 법정마감+5일 사용
      ※ 제출기한 연장신고서는 두 날짜 산출에서 뺀다 (NOT_EXTENSION_SQL).
      ※ 묶음 키 `disclosures.year` 는 2026-12-17 부터 보고서명 기간 연도다 (PIT-A,
        dart_ingest.disclosure_key_year). 기존 행은 scripts/pit_reclassify_disclosures.py.

    ⚠ PIT-AMEND-002 (2026-07-12 수정): 종전에는 `MAX(rcept_dt) if MAX > MIN`으로
    **is_amendment를 보지 않고** 계산했다. 그래서 같은 보고서에 공시 행이 2개 이상이기만
    하면(정정이 아닌 재공시·중복 접수여도) 정정 플래그가 붙었다 — 운영 DB 실측 결과
    amendment_from이 붙은 86,379행 중 10,226행이 정정공시가 아예 없는 오탐이었다.
    이 오탐은 load_pit_series의 "정정 미공개 → 원본값/제외" 분기를 근거 없이 발동시켜
    유니버스를 축소시킨다.

    MAX(정정일)을 쓰는 이유: financials.amount는 DART가 주는 **최신 버전**(마지막 정정
    반영본)이다. 따라서 그 값이 시장에 완전히 공개된 시점은 마지막 정정일이다.
    (MIN을 쓰면 첫 정정 시점부터 최종 정정값을 쓰게 돼 룩어헤드가 남는다.)
    """
    cur.execute(
        """
        SELECT MIN(rcept_dt),
               MAX(rcept_dt) FILTER (WHERE is_amendment)
        FROM disclosures
        WHERE ticker = %s AND year = %s AND report_type = %s
          AND """ + NOT_EXTENSION_SQL + """
        """,
        (ticker, year, report_type),
    )
    row = cur.fetchone()
    if row and row[0]:
        min_dt, max_amend_dt = row
        amendment_from = (
            max_amend_dt if (max_amend_dt is not None and max_amend_dt > min_dt) else None
        )
        return min_dt, amendment_from, False

    yr_off, mo, day = FALLBACK_OFFSET[report_type]
    fb_date = date(year + yr_off, mo, day)
    return fb_date, None, True


def source_rcept_no(cur, ticker: str, year: int, report_type: str) -> str | None:
    """기간 키의 출처 접수번호 = **비정정 최초 공시** (없으면 최초 공시).

    §1-1 (2026-12-17): 종전에는 ORDER BY 없이 LIMIT 1 이라 무작위였다 (진단 §1-1).
    값의 출처가 아니라 '그 기간 원 공시'를 가리킨다 — amount 는 최신 정정 반영본이다.
    """
    cur.execute(
        """
        SELECT rcept_no FROM disclosures
        WHERE ticker = %s AND year = %s AND report_type = %s
          AND """ + NOT_EXTENSION_SQL + """
        ORDER BY COALESCE(is_amendment, FALSE), rcept_dt, rcept_no
        LIMIT 1
        """,
        (ticker, year, report_type),
    )
    row = cur.fetchone()
    return row[0] if row else None


def build_financials_pit(ticker: str | None = None, *, rewrite_reason: str) -> None:
    """
    financials 테이블 → financials_pit 변환. **기존 행을 다시 쓴다** (ON CONFLICT DO UPDATE).
    fallback_used=TRUE: 법정마감+5일 사용 (룩어헤드 오염 없음, 항상 실제 공시일보다 늦음).

    rewrite_reason: 재무 재작성 허용 경로 (ingest.fin_rewrite.REWRITE_REASONS). 기본값 없음 —
    DB 에 닿기 전에 검사한다.
    """
    check_rewrite('build_financials_pit', rewrite_reason)
    with db_conn() as conn:
        cur  = conn.cursor()
        cur2 = conn.cursor()

        if ticker:
            cur.execute(
                """
                SELECT DISTINCT ticker, corp_code, year, report_type, fs_div
                FROM financials WHERE ticker = %s
                """,
                (ticker,),
            )
        else:
            cur.execute(
                """
                SELECT DISTINCT ticker, corp_code, year, report_type, fs_div
                FROM financials
                ORDER BY ticker, year, report_type
                """
            )

        groups = cur.fetchall()
        log.info(f'PIT 변환 대상 그룹: {len(groups)}개')
        saved = 0

        for tkr, corp_code, year, report_type, fs_div in groups:
            avail, amend_from, fallback = resolve_dates(cur2, tkr, year, report_type)

            rcept_no = source_rcept_no(cur2, tkr, year, report_type)

            # 해당 그룹의 계정 목록 조회 (original_amount 포함)
            cur2.execute(
                """
                SELECT account_nm, amount, original_amount FROM financials
                WHERE ticker = %s AND year = %s AND report_type = %s AND fs_div = %s
                """,
                (tkr, year, report_type, fs_div),
            )
            accounts = cur2.fetchall()
            if not accounts:
                continue

            pit_rows = [
                (tkr, corp_code, year, report_type, fs_div,
                 account_nm, amount, original_amount,
                 avail, amend_from, rcept_no, fallback)
                for account_nm, amount, original_amount in accounts
            ]
            cur2.executemany(
                """
                INSERT INTO financials_pit
                    (ticker, corp_code, year, report_type, fs_div,
                     account_nm, amount, original_amount,
                     available_from, amendment_from,
                     source_rcept_no, fallback_used)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (ticker, year, report_type, fs_div, account_nm)
                DO UPDATE SET
                    amount          = EXCLUDED.amount,
                    original_amount = EXCLUDED.original_amount,
                    available_from  = EXCLUDED.available_from,
                    amendment_from  = EXCLUDED.amendment_from,
                    source_rcept_no = EXCLUDED.source_rcept_no,
                    fallback_used   = EXCLUDED.fallback_used
                """,
                pit_rows,
            )
            saved += len(pit_rows)

        log.info(f'PIT 변환 완료: {saved}개 저장')


def check_fallback_rate(sample_tickers: list[str] | None = None) -> float:
    """
    fallback_used 비율 계산.
    Phase 0A 게이팅 기준: 20% 초과 시 경고.
    """
    with db_conn() as conn:
        cur = conn.cursor()
        if sample_tickers:
            cur.execute(
                """
                SELECT COUNT(*) FILTER (WHERE fallback_used) * 1.0 / COUNT(*)
                FROM financials_pit
                WHERE ticker = ANY(%s)
                """,
                (sample_tickers,),
            )
        else:
            cur.execute(
                "SELECT COUNT(*) FILTER (WHERE fallback_used) * 1.0 / COUNT(*) FROM financials_pit"
            )
        row = cur.fetchone()
        rate = float(row[0]) if row and row[0] else 0.0

    if rate > 0.20:
        log.error(f'fallback_used 비율 {rate:.1%} > 20% — Phase 0A 게이팅 위반')
    else:
        log.info(f'fallback_used 비율: {rate:.1%} (정상)')
    return rate


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--ticker', help='단일 종목만 변환')
    parser.add_argument('--check-fallback', action='store_true')
    parser.add_argument('--rewrite-reason', choices=sorted(REWRITE_REASONS),
                        help='financials_pit 기존 행 재작성 사유 (필수, ingest.fin_rewrite)')
    args = parser.parse_args()

    if args.check_fallback:
        check_fallback_rate()
    else:
        if not args.rewrite_reason:
            parser.error('--rewrite-reason 필요 (financials_pit 재빌드는 기존 행을 다시 쓴다)')
        build_financials_pit(ticker=args.ticker, rewrite_reason=args.rewrite_reason)


if __name__ == '__main__':
    main()
