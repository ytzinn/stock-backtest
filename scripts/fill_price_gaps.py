"""
가격 결측 채우기 (2026-12-17 사용자 승인) — **수집 실패로 판정된 결측만**, 삽입만 (기존 행 불변, new_ticker 의미).

    python -m scripts.fill_price_gaps --ticker 0011T0 --from 20260522 --to 20261216 --plan
    python -m scripts.fill_price_gaps --ticker 047820 --from 20260511 --to 20260521 --apply

원천: 2026-09-10 이전 = pykrx(adjusted=True, 그 구간은 KRX 공식 종가와 일치), 2026-09-11 이후 = KRX 수정주가.
연속성 (상대 차 0.5% 이내, 하나라도 어긋나면 중단):
  ① 공백 앞 기존 행  vs pykrx 같은 날 (또는 KRX 수정값 — 앞 행이 9/11 이후면)
  ② 공백 뒤 기존 행  vs 같은 원천 같은 날 (뒤 행이 있을 때)
  ③ 9/11 경계        pykrx 9/11 vs KRX 수정 9/11 (공백이 9/11 을 걸칠 때)
정지일(거래량 0)도 KRX·pykrx 가 주는 대로 넣는다 — 결측 판정은 호출 전에 사람이 했다.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
from decimal import Decimal

from ingest import krx_ohlcv as K
from ingest import price_ingest as PI
from ingest.calendar_kr import previous_session, sessions
from ingest.connection import db_conn

SPLIT = date(2026, 9, 11)      # 이 날부터 KRX
TOL = Decimal('0.005')
COLS = ('ticker', 'date', 'open', 'high', 'low', 'close', 'adj_close', 'volume', 'turnover', 'is_suspended')


def _pykrx(t: str, a: date, b: date) -> dict[date, dict]:
    df = PI._fetch_df(t, a.strftime('%Y%m%d'), b.strftime('%Y%m%d'))
    if df is None:
        return {}
    return {r[1]: dict(zip(COLS, r)) for r in PI._rows_from_df(t, df)}


def _close(x) -> Decimal:
    return Decimal(str(x))


def build(cur, t: str, g0: date, g1: date, end: date) -> tuple[list[dict], list[str]]:
    cur.execute('SELECT MAX(date) FROM price_history WHERE ticker = %s AND date < %s', (t, g0))
    before = cur.fetchone()[0]
    cur.execute('SELECT MIN(date) FROM price_history WHERE ticker = %s AND date > %s', (t, g1))
    after = cur.fetchone()[0]
    cur.execute('SELECT date, close FROM price_history WHERE ticker = %s AND date = ANY(%s)',
                (t, [x for x in (before, after) if x]))
    ph = {d: _close(c) for d, c in cur.fetchall()}
    checks, rows = [], []

    krx_adj: dict[date, dict] = {}
    if g1 >= SPLIT or (after and after >= SPLIT) or (before and before >= SPLIT):
        s = K.load_series(cur, t, SPLIT, end)
        ev = K.detect_events(s, sessions(SPLIT, end))
        if any(e.kind == 'anomaly' for e in ev):
            raise RuntimeError(f'{t}: KRX 구간 이상 계수 {ev} — 중단')
        krx_adj = {r['date']: r for r in K.adjust_series(s, ev)}

    py: dict[date, dict] = {}
    if g0 < SPLIT:
        lo = before or g0
        hi = min(max(g1, after or g1), SPLIT)
        py = _pykrx(t, lo - timedelta(days=0), hi)

    def src(d: date):
        return krx_adj.get(d) if d >= SPLIT else py.get(d)

    for d in sessions(g0, g1):
        r = src(d)
        if r is None:
            raise RuntimeError(f'{t}: {d} 원천 행 없음 — 중단')
        rows.append(r)

    def check(label, d, ref):
        r = src(d)
        if r is None:
            raise RuntimeError(f'{t}: 연속성 {label} {d} 원천 행 없음')
        ratio = _close(r['close']) / ref
        checks.append(f'{label} {d}: 기존 {ref} / 원천 {r["close"]} → 비 {ratio:.6f}')
        if abs(ratio - 1) > TOL:
            raise RuntimeError(f'{t}: 연속성 {label} 불일치 — {checks[-1]}')

    if before:
        check('앞', before, ph[before])
    if after:
        check('뒤', after, ph[after])
    if g0 < SPLIT <= g1:
        if SPLIT not in py:
            raise RuntimeError(f'{t}: pykrx {SPLIT} 행 없음 — 9/11 경계 검사 불가')
        check('9/11', SPLIT, _close(py[SPLIT]['close']))
    return rows, checks


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--ticker', required=True)
    ap.add_argument('--from', dest='g0', required=True)
    ap.add_argument('--to', dest='g1', required=True)
    ap.add_argument('--end', default=None)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--plan', action='store_true')
    g.add_argument('--apply', action='store_true')
    a = ap.parse_args()
    p = lambda s: datetime.strptime(s, '%Y%m%d').date()  # noqa: E731
    end = p(a.end) if a.end else previous_session(K.today_kst())
    with db_conn() as conn:
        cur = conn.cursor()
        rows, checks = build(cur, a.ticker, p(a.g0), p(a.g1), end)
        cur.execute('SELECT COUNT(*) FROM price_history WHERE ticker = %s AND date BETWEEN %s AND %s',
                    (a.ticker, p(a.g0), p(a.g1)))
        existing = cur.fetchone()[0]
        print(a.ticker, f'채울 행 {len(rows)} (pykrx {sum(1 for r in rows if r["date"] < SPLIT)}, KRX {sum(1 for r in rows if r["date"] >= SPLIT)}),',
              f'공백 구간 기존 행 {existing}')
        for c in checks:
            print('  ', c)
        if existing:
            raise RuntimeError('공백 구간에 기존 행이 있다 — 결측 판정을 다시 하라')
        if a.apply:
            n = PI._insert_new_rows(cur, rows)
            print('  삽입', n)
        else:
            conn.rollback()


if __name__ == '__main__':
    main()
