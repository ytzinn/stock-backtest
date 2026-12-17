"""
종목 마스터 증분 갱신 — **추가만** (2026-12-17 사용자 승인).

    python -m ingest.stock_master_ingest --end 20261216 [--dry-run]

end 일자 KRX 응답(KOSPI·KOSDAQ)에서 stocks 에 없는 코드를 넣는다. 기존 행은 수정·삭제하지 않는다
(INSERT … ON CONFLICT DO NOTHING). 전면 재구성 `scripts/rebuild_stocks_from_krx.py` 는 재무 테이블까지
TRUNCATE 하므로 일별로 쓰지 않는다 — 그 결과 2026-07-14 이후 마스터 갱신이 없어 보통주 신규 상장 49개가 빠져 있었다.

판정:
  is_excluded  이름 규칙 EXCLUDE_NAME_PATTERNS (스팩·리츠·펀드·ETF 등) — rebuild_stocks_from_krx 와 같은 규칙
  listed_date  krx_daily_ohlcv 에서 그 종목의 첫 날이 원본 테이블 첫 날보다 뒤면 그 날(= 상장 첫 거래일),
               아니면 NULL (상장기간 판정은 가격이력 프록시 — CORR-HARD-001)
  corp_code    NULL. 재무 수집(dart_ingest)이 법인코드 미매핑 종목을 발견하면 매핑한다
시총: 새로 넣은 종목의 과거 시총을 krx_daily_snapshot 에서 채운다 (최초 수집, 기존 행 불변).
가격: price_ingest 의 신규 종목 경로가 krx_daily_ohlcv 구간을 채운다.
"""
from __future__ import annotations

import argparse
import logging
from datetime import datetime

from ingest import krx_ohlcv as K
from ingest.calendar_kr import previous_session
from ingest.connection import db_conn
from ingest.logging_config import configure_logging

configure_logging('stock_master.log')
log = logging.getLogger(__name__)

EXCLUDE_NAME_PATTERNS = [
    '스팩', '기업인수목적', '리츠',
    '선박펀드', '인프라펀드', '해운펀드',
    'ETF', 'ETN', 'KODEX', 'TIGER', 'KBSTAR', 'ARIRANG', 'HANARO',
]


def is_excluded_name(corp_name: str) -> tuple[bool, str | None]:
    for p in EXCLUDE_NAME_PATTERNS:
        if p in corp_name:
            return True, f'사전제외: {p!r} 포함'
    return False, None


def plan_new(rows: list[dict], existing: set[str]) -> list[dict]:
    """KRX 하루치 → stocks 에 없는 종목의 삽입 행 (순수 함수)."""
    out = []
    for r in sorted(rows, key=lambda x: x['ticker']):
        if r['ticker'] in existing:
            continue
        ex, why = is_excluded_name(r.get('name') or '')
        out.append({'ticker': r['ticker'], 'corp_name': r.get('name') or r['ticker'],
                    'market': r['market'], 'is_excluded': ex, 'exclude_reason': why})
    return out


def ingest(end, dry_run: bool = False) -> list[dict]:
    rows = K.fetch_day(end)
    if not rows:
        raise K.KrxDataNotReady(f'{end}: KRX 0행')
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute('SELECT ticker FROM stocks')
        new = plan_new(rows, {r[0] for r in cur.fetchall()})
        cur.execute('SELECT MIN(date) FROM krx_daily_ohlcv')
        table_first = cur.fetchone()[0]
        for n in new:
            cur.execute('SELECT MIN(date) FROM krx_daily_ohlcv WHERE ticker = %s', (n['ticker'],))
            first = cur.fetchone()[0]
            n['listed_date'] = first if (first and table_first and first > table_first) else None
        if dry_run:
            conn.rollback()
            return new
        cur.executemany(
            """
            INSERT INTO stocks (ticker, corp_name, market, is_excluded, exclude_reason, listed_date, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, now())
            ON CONFLICT (ticker) DO NOTHING
            """,
            [(n['ticker'], n['corp_name'], n['market'], n['is_excluded'], n['exclude_reason'], n['listed_date'])
             for n in new],
        )
        tickers = [n['ticker'] for n in new if not n['is_excluded']]
        if tickers:
            cur.execute(
                """
                INSERT INTO market_cap_history (ticker, date, market_cap, shares, source)
                SELECT ticker, date, market_cap, shares, 'krx_snapshot' FROM krx_daily_snapshot
                WHERE ticker = ANY(%s) AND market_cap IS NOT NULL AND shares IS NOT NULL
                ON CONFLICT (ticker, date) DO NOTHING
                """,
                (tickers,),
            )
            log.info(f'신규 종목 시총 최초 적재: {cur.rowcount}행')
    log.info(f'종목 마스터 {end}: 신규 {len(new)}개 (제외 {sum(n["is_excluded"] for n in new)}개)')
    return new


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--end', default=None, help='YYYYMMDD, 기본 = 직전 XKRX 거래일(KST)')
    ap.add_argument('--dry-run', action='store_true')
    a = ap.parse_args()
    end = datetime.strptime(a.end, '%Y%m%d').date() if a.end else previous_session(K.today_kst())
    for n in ingest(end, dry_run=a.dry_run):
        print(n['ticker'], n['corp_name'], n['market'], n['listed_date'], n['is_excluded'], n['exclude_reason'] or '')


if __name__ == '__main__':
    main()
