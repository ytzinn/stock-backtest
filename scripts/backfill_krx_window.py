"""
KRX 원본 구간 백필 (2026-12-17 사용자 승인) — **행 추가만**.

    python -m scripts.backfill_krx_window --from 20260717 --to 20260910 [--plan]

날짜별로 KRX Open API 하루치를 받아
  krx_daily_snapshot : 그 날짜 행이 하나도 없을 때만 넣는다 (있으면 그 날짜 건너뜀 — 기존 행 불변)
  krx_daily_ohlcv    : (ticker, date) 충돌 시 넣지 않음 (원본 테이블, 재작성 금지)
market_cap_history 는 건드리지 않는다 (재발행 때 krx_pit 재구축).
거래일 판정은 XKRX 달력. 거래일인데 0행이면 중단.
"""
from __future__ import annotations

import argparse
from datetime import datetime

from ingest import krx_ohlcv as K
from ingest.calendar_kr import sessions
from ingest.connection import db_conn


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--from', dest='a', required=True)
    ap.add_argument('--to', dest='b', required=True)
    ap.add_argument('--plan', action='store_true')
    x = ap.parse_args()
    p = lambda s: datetime.strptime(s, '%Y%m%d').date()  # noqa: E731
    days = sessions(p(x.a), p(x.b))
    tot = {'snap_days': 0, 'snap_rows': 0, 'ohlcv_rows': 0, 'snap_skipped_days': 0}
    for d in days:
        with db_conn() as conn:
            cur = conn.cursor()
            cur.execute('SELECT COUNT(*) FROM krx_daily_snapshot WHERE date = %s', (d,))
            has_snap = cur.fetchone()[0] > 0
            cur.execute('SELECT COUNT(*) FROM krx_daily_ohlcv WHERE date = %s', (d,))
            has_ohlcv = cur.fetchone()[0] > 0
            if x.plan:
                print(d, 'snapshot 있음' if has_snap else 'snapshot 없음', 'ohlcv 있음' if has_ohlcv else 'ohlcv 없음')
                continue
            if has_snap and has_ohlcv:
                tot['snap_skipped_days'] += 1
                continue
            rows = K.fetch_day(d)
            if not rows:
                raise K.KrxDataNotReady(f'{d}: 거래일인데 KRX 0행')
            cols = K._COLS
            cur.executemany(
                f"INSERT INTO krx_daily_ohlcv (date, {', '.join(cols)}) VALUES (%s, {', '.join(['%s'] * len(cols))}) "
                "ON CONFLICT (ticker, date) DO NOTHING",
                [(d, *[r[c] for c in cols]) for r in rows])
            tot['ohlcv_rows'] += cur.rowcount
            if has_snap:
                tot['snap_skipped_days'] += 1
            else:
                cur.executemany(
                    """INSERT INTO krx_daily_snapshot (ticker, date, market, shares, market_cap, close_price)
                       VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (ticker, date) DO NOTHING""",
                    [(r['ticker'], d, r['market'], r['shares'],
                      int(r['market_cap']) if r['market_cap'] is not None else None, int(r['close'])) for r in rows])
                tot['snap_days'] += 1
                tot['snap_rows'] += cur.rowcount
    print(len(days), '거래일', tot)


if __name__ == '__main__':
    main()
