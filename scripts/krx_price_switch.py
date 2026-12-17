"""
가격 원천 전환 (일회성, 2026-12-17 사용자 승인): price_history 2026-09-14 이후를 KRX 공식 값으로 교체.

    python -m scripts.krx_price_switch --fetch            # krx_daily_ohlcv 에 9/11~end 원본 적재 (price_history 무변경)
    python -m scripts.krx_price_switch --plan  --report out.json   # 쓰기 없음, 종목별 판정
    python -m scripts.krx_price_switch --apply --report out.json   # 보류 기록 + 교체 (rewrite_reason='krx_official')

종목별 판정:
  hold(anomaly)  구간 안에 이상 계수(factor_up·after_suspension·extreme·gap) → 교체 보류, price_hold 기록
  hold(anchor)   기존 9/11 행 ≠ KRX 9/11 × 이후 계수 누적 (상대 차 > ANCHOR_TOL)
                 → 이어붙이면 9/11 이전 행도 고쳐야 한다. 이번 범위(9/11 이전 행 변경 0) 밖이라 보류
  replace        9/14~end 행을 KRX 수정주가로 upsert, 신규 날짜는 삽입
대상 = stocks.is_excluded = FALSE (종전 pykrx 경로와 같은 범위). 스팩·리츠 등 제외 종목과
stocks 에 없는 코드는 건너뛴다.
9/11 이전 행은 쓰지 않는다 — write_rows 가 KRX_OFFICIAL_FROM 이전 날짜를 거부하고,
적용 후 `date < 9/14 AND updated_at >= 시작시각` 이 0 인지 검사한다.
"""
from __future__ import annotations

import argparse
import json
import logging
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal

from ingest import krx_ohlcv as K
from ingest import price_ingest as PI
from ingest.calendar_kr import previous_session, sessions
from ingest.connection import db_conn
from ingest.schema_guard import PRICE_INGEST, require_schema

log = logging.getLogger('krx_price_switch')
ANCHOR = date(2026, 9, 11)
START = PI.KRX_OFFICIAL_FROM
ANCHOR_TOL = Decimal('0.005')


def fetch(end: date) -> None:
    days = sessions(ANCHOR, end)
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT DISTINCT date FROM krx_daily_ohlcv WHERE date BETWEEN %s AND %s", (ANCHOR, end))
        have = {r[0] for r in cur.fetchall()}
    for d in days:
        if d in have:
            continue
        rows = K.fetch_day(d)
        if not rows:
            raise K.KrxDataNotReady(f'{d}: 거래일인데 0행')
        with db_conn() as conn:
            n, diff = K.store_day(conn.cursor(), d, rows)
        log.info(f'{d}: 신규 {n}행 (값 차이 {diff})')
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(DISTINCT date) FROM krx_daily_ohlcv WHERE date BETWEEN %s AND %s", (ANCHOR, end))
        got = cur.fetchone()[0]
    if got != len(days):
        raise RuntimeError(f'krx_daily_ohlcv 거래일 {got} ≠ XKRX {len(days)}')
    log.info(f'원본 적재 완료: {got}거래일 ({ANCHOR}~{end})')


def plan(end: date) -> dict:
    days = sessions(ANCHOR, end)
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT date, {', '.join(K._COLS)} FROM krx_daily_ohlcv "
                    "WHERE date BETWEEN %s AND %s ORDER BY ticker, date", (ANCHOR, end))
        names = ('date',) + K._COLS
        series = defaultdict(list)
        for row in cur.fetchall():
            r = dict(zip(names, row))
            series[r['ticker']].append(r)
        active = PI.active_tickers(cur)
        out_scope = sorted(t for t in series if t not in active)
        for t in out_scope:
            del series[t]
        cur.execute("SELECT ticker, close FROM price_history WHERE date = %s", (ANCHOR,))
        anchor = {t: c for t, c in cur.fetchall()}
        cur.execute("SELECT DISTINCT ticker FROM price_history WHERE date < %s", (START,))
        has_old = {r[0] for r in cur.fetchall()}
        cur.execute("SELECT ticker, COUNT(*) FROM price_history WHERE date >= %s GROUP BY ticker", (START,))
        ph_new = dict(cur.fetchall())

    out = {'anchor': str(ANCHOR), 'start': str(START), 'end': str(end), 'sessions': len(days),
           'replace': {}, 'hold': {}, 'events_normal': {}, 'not_in_krx': {}}
    for t, s in sorted(series.items()):
        ev = K.detect_events(s, days)
        bad = [e for e in ev if e.kind == 'anomaly']
        if bad:
            e = bad[0]
            out['hold'][t] = {'reason': e.reason, 'since': str(e.date),
                              'detail': f'factor={e.factor:.6f}', 'n_anomaly': len(bad)}
            continue
        if s[0]['date'] != ANCHOR:
            if t in has_old:
                out['hold'][t] = {'reason': 'gap', 'since': str(s[0]['date']),
                                  'detail': f'{ANCHOR} KRX 행 없음, 그 이전 price_history 있음'}
                continue
        else:
            adj0 = Decimal(str(K.adjust_series(s, ev)[0]['close']))
            ph0 = anchor.get(t)
            if ph0 is None:
                if t in has_old:
                    out['hold'][t] = {'reason': 'anchor_mismatch', 'since': str(ANCHOR),
                                      'detail': f'{ANCHOR} price_history 행 없음'}
                    continue
            elif abs(adj0 / Decimal(ph0) - 1) > ANCHOR_TOL:
                out['hold'][t] = {'reason': 'anchor_mismatch', 'since': str(ANCHOR),
                                  'detail': f'price_history {ph0} vs KRX 수정 {adj0:.2f} '
                                            f'(비 {Decimal(ph0) / adj0:.4f})'}
                continue
        n_rows = sum(1 for r in s if r['date'] >= START)
        out['replace'][t] = n_rows
        if ev:
            out['events_normal'][t] = [(str(e.date), f'{e.factor:.6f}') for e in ev]
    out['not_in_krx'] = {t: n for t, n in ph_new.items() if t not in series}
    out['summary'] = {
        'tickers_krx_in_scope': len(series), 'out_of_scope_skipped': len(out_scope),
        'replace': len(out['replace']),
        'replace_rows': sum(out['replace'].values()),
        'hold': len(out['hold']),
        'hold_by_reason': _count(v['reason'] for v in out['hold'].values()),
        'normal_event_tickers': len(out['events_normal']),
        'ph_tickers_ge_start_not_in_krx': len(out['not_in_krx']),
    }
    return out


def _count(it) -> dict:
    c: dict = {}
    for x in it:
        c[x] = c.get(x, 0) + 1
    return c


def _counts(cur) -> dict:
    cur.execute("SELECT COUNT(*), COUNT(DISTINCT ticker), MAX(date) FROM price_history WHERE date >= %s", (START,))
    n, nt, mx = cur.fetchone()
    cur.execute("SELECT COUNT(*) FROM price_history WHERE date < %s", (START,))
    old = cur.fetchone()[0]
    return {'rows_ge_start': n, 'tickers_ge_start': nt, 'max_date': str(mx), 'rows_lt_start': old}


def apply(p: dict, end: date) -> dict:
    t0 = datetime.now(timezone.utc)
    days = sessions(ANCHOR, end)
    with db_conn() as conn:
        cur = conn.cursor()
        before = _counts(cur)
        for t, h in p['hold'].items():
            K.add_hold(cur, t, date.fromisoformat(h['since']), h['reason'], h['detail'])
        written = 0
        for t in p['replace']:
            s = K.load_series(cur, t, ANCHOR, end)
            rows = [r for r in K.adjust_series(s, K.detect_events(s, days)) if r['date'] >= START]
            written += PI.write_rows(cur, rows, rewrite_reason='krx_official')
        cur.execute("SELECT COUNT(*) FROM price_history WHERE date < %s AND updated_at >= %s", (START, t0))
        touched_old = cur.fetchone()[0]
        if touched_old:
            raise RuntimeError(f'{START} 이전 행 {touched_old}개가 바뀌었다 — 롤백')
        after = _counts(cur)
    return {'started_at': t0.isoformat(), 'before': before, 'after': after,
            'rows_written': written, 'rows_lt_start_touched': touched_old}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    ap = argparse.ArgumentParser()
    ap.add_argument('--end', default=None, help='YYYYMMDD, 기본 = 직전 XKRX 거래일(KST)')
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--fetch', action='store_true')
    g.add_argument('--plan', action='store_true')
    g.add_argument('--apply', action='store_true')
    ap.add_argument('--report', default=None)
    a = ap.parse_args()
    require_schema(PRICE_INGEST, who='krx_price_switch')
    end = (datetime.strptime(a.end, '%Y%m%d').date() if a.end else previous_session(K.today_kst()))
    if a.fetch:
        fetch(end)
        return
    p = plan(end)
    res = {'plan': p}
    if a.apply:
        res['apply'] = apply(p, end)
    print(json.dumps({'summary': p['summary'], **({'apply': res['apply']} if a.apply else {})},
                     ensure_ascii=False, indent=1, default=str))
    if a.report:
        with open(a.report, 'w', encoding='utf-8') as f:
            json.dump(res, f, ensure_ascii=False, indent=1, default=str)


if __name__ == '__main__':
    main()
