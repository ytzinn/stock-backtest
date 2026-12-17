"""
신규 등록 종목 가격 최초 수집 (일회성, 2026-12-17 사용자 승인). 삽입만 — 기존 행 불변 (new_ticker).

    python -m scripts.backfill_new_stocks --end 20261216 --plan
    python -m scripts.backfill_new_stocks --end 20261216 --apply

대상 = stocks.is_excluded = FALSE 이고 price_history 행이 없는 종목.
  KRX 원본 첫 날 = 원본 테이블 첫 날(2026-09-11)  → 그 이전에 상장. pykrx(adjusted=True) 2014-01-01~2026-09-10 +
                                                  KRX 수정주가 2026-09-11~end. 연속성: pykrx 9/11 ≈ KRX 수정 9/11 (0.5%)
  KRX 원본 첫 날이 그보다 뒤                       → 그 날 상장. KRX 구간만
  구간 안 이상 계수                               → price_hold, 삽입 안 함
pykrx 는 2026-09-11 이전에는 KRX 공식 종가와 일치한다(2026-12-17 실측). 9/14 이후 값은 쓰지 않는다.
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime
from decimal import Decimal

from ingest import krx_ohlcv as K
from ingest import price_ingest as PI
from ingest.calendar_kr import previous_session, sessions
from ingest.connection import db_conn

ANCHOR = date(2026, 9, 11)
TOL = Decimal('0.005')


def _pykrx_rows(t: str) -> list[dict]:
    df = PI._fetch_df(t, PI.DEFAULT_START, '20260911')
    if df is None:
        return []
    cols = ('ticker', 'date', 'open', 'high', 'low', 'close', 'adj_close', 'volume', 'turnover', 'is_suspended')
    return [dict(zip(cols, r)) for r in PI._rows_from_df(t, df)]


def plan(end: date) -> dict:
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("""SELECT s.ticker, s.corp_name FROM stocks s WHERE s.is_excluded = FALSE
                       AND NOT EXISTS (SELECT 1 FROM price_history p WHERE p.ticker = s.ticker)
                       AND EXISTS (SELECT 1 FROM krx_daily_ohlcv k WHERE k.ticker = s.ticker) ORDER BY 1""")
        targets = cur.fetchall()
        cur.execute('SELECT MIN(date) FROM krx_daily_ohlcv')
        table_first = cur.fetchone()[0]
        out = {}
        for t, nm in targets:
            cur.execute('SELECT MIN(date) FROM krx_daily_ohlcv WHERE ticker = %s', (t,))
            first = cur.fetchone()[0]
            s = K.load_series(cur, t, first, end)
            ev = K.detect_events(s, sessions(first, end))
            bad = [e for e in ev if e.kind == 'anomaly']
            rec = {'name': nm, 'krx_first': str(first), 'events': [(str(e.date), f'{e.factor:.6f}', e.kind) for e in ev]}
            if bad:
                rec.update(action='hold', reason=bad[0].reason, since=str(bad[0].date)); out[t] = rec; continue
            krx_rows = K.adjust_series(s, ev)
            if first > table_first:
                rec.update(action='krx_only', listed_date_est=str(first), krx_rows=len(krx_rows), pykrx_rows=0)
                out[t] = rec; continue
            py = _pykrx_rows(t)
            p911 = next((r for r in py if r['date'] == ANCHOR), None)
            if p911 is None or not p911['close']:
                rec.update(action='hold', reason='anchor_mismatch', since=str(ANCHOR), detail='pykrx 9/11 행 없음')
                out[t] = rec; continue
            ratio = Decimal(str(p911['close'])) / Decimal(str(krx_rows[0]['close']))
            rec.update(pykrx_first=str(py[0]['date']), anchor_ratio=f'{ratio:.6f}')
            if abs(ratio - 1) > TOL:
                rec.update(action='hold', reason='anchor_mismatch', since=str(ANCHOR),
                           detail=f'pykrx 9/11 {p911["close"]} vs KRX 수정 {krx_rows[0]["close"]:.2f}')
                out[t] = rec; continue
            rec.update(action='pykrx+krx', listed_date_est=str(py[0]['date']) if py[0]['date'] > date(2014, 1, 2) else '2014-01-02 이전',
                       pykrx_rows=sum(1 for r in py if r['date'] < ANCHOR), krx_rows=len(krx_rows))
            out[t] = rec
    return out


def apply(p: dict, end: date) -> int:
    n = 0
    with db_conn() as conn:
        cur = conn.cursor()
        for t, rec in p.items():
            if rec['action'] == 'hold':
                K.add_hold(cur, t, date.fromisoformat(rec['since']), rec['reason'], rec.get('detail', '신규 종목 최초 수집'))
                continue
            first = date.fromisoformat(rec['krx_first'])
            s = K.load_series(cur, t, first, end)
            rows = K.adjust_series(s, K.detect_events(s, sessions(first, end)))
            if rec['action'] == 'pykrx+krx':
                rows = [r for r in _pykrx_rows(t) if r['date'] < ANCHOR] + rows
            n += PI._insert_new_rows(cur, rows)
    return n


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--end', default=None)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--plan', action='store_true')
    g.add_argument('--apply', action='store_true')
    ap.add_argument('--report', default=None)
    a = ap.parse_args()
    end = datetime.strptime(a.end, '%Y%m%d').date() if a.end else previous_session(K.today_kst())
    p = plan(end)
    if a.apply:
        print('inserted rows', apply(p, end))
    for t, r in p.items():
        print(t, json.dumps(r, ensure_ascii=False))
    if a.report:
        json.dump(p, open(a.report, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
