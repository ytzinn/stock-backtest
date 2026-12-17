"""
price_hold 보류 종목 해제 (2026-12-17). 종목별로 이상 계수를 '수정 이벤트' 또는 '비수정(재평가)' 로
사람이 판정한 뒤에만 실행한다. 판정은 --decisions JSON 으로 받는다:

    {"192440": {"plan": "C", "adjust": ["2026-12-14"], "basis": "DART 20261127... 주식분할결정"}, ...}

  adjust   : 수정 이벤트로 인정할 이벤트일 목록 (계수 적용). 목록에 없는 이상 이벤트는 계수 1(비수정).
  정상 이벤트(분할·무상 등 판정 불필요분)는 항상 적용한다.

처리 (종목별, 한 트랜잭션):
  1. KRX 원본 9/11~end → 위 판정대로 수정주가 산출
  2. 9/11 연속성: g = KRX 수정 9/11 / 기존 9/11. |g−1| > 0.5% 이면 9/14 이전 행 × g
     (rewrite_reason='adj_detected' — 기존 경로. 계획(plan) B·C 에서만 허용, 그 밖은 중단)
  3. 9/14~end 행 교체 (rewrite_reason='krx_official')
  4. price_hold.resolved_at·resolution 기록

    python -m scripts.resolve_price_hold --decisions d.json --plan            # 쓰기 없음
    python -m scripts.resolve_price_hold --decisions d.json --apply --only 192440 290740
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
from ingest.schema_guard import PRICE_INGEST, require_schema

ANCHOR = date(2026, 9, 11)
START = PI.KRX_OFFICIAL_FROM
TOL = Decimal('0.005')
RESCALE_PLANS = {'B', 'C'}


def _decide_events(series, days, adjust: set[str]) -> list[K.Event]:
    out = []
    for e in K.detect_events(series, days):
        if e.kind == 'normal':
            out.append(e)
        elif e.reason == 'gap':
            raise ValueError(f'{e.date} 누락(gap) — 자동 해제 대상 아님')
        elif str(e.date) in adjust:
            out.append(K.Event(e.date, e.factor, 'normal', None))
        # 그 밖의 이상 이벤트 = 비수정(재평가): 계수 1, 이벤트로 넣지 않는다
    return out


def plan_one(cur, t: str, dec: dict, end: date) -> dict:
    days = sessions(ANCHOR, end)
    s = K.load_series(cur, t, ANCHOR, end)
    if not s or s[0]['date'] != ANCHOR:
        raise ValueError(f'{t}: {ANCHOR} KRX 원본 없음')
    ev = _decide_events(s, days, set(dec.get('adjust', [])))
    rows = K.adjust_series(s, ev)
    cur.execute('SELECT close FROM price_history WHERE ticker = %s AND date = %s', (t, ANCHOR))
    ph = cur.fetchone()
    if ph is None:
        raise ValueError(f'{t}: price_history {ANCHOR} 행 없음')
    g = Decimal(str(rows[0]['close'])) / Decimal(ph[0])
    need = abs(g - 1) > TOL
    cur.execute('SELECT COUNT(*) FROM price_history WHERE ticker = %s AND date < %s', (t, START))
    n_old = cur.fetchone()[0]
    return {'ticker': t, 'plan': dec['plan'], 'g': g, 'rescale_old': need,
            'old_rows': n_old if need else 0, 'new_rows': sum(1 for r in rows if r['date'] >= START),
            'rows': [r for r in rows if r['date'] >= START],
            'events_applied': [(str(e.date), f'{e.factor:.6f}') for e in ev]}


def apply_one(cur, p: dict, dec: dict) -> None:
    t = p['ticker']
    if p['rescale_old']:
        if p['plan'] not in RESCALE_PLANS:
            raise ValueError(f"{t}: 계획 {p['plan']} 인데 9/14 이전 행 조정 필요(g={p['g']:.6f}) — 중단")
        PI.rescale_history(cur, t, START, p['g'], rewrite_reason='adj_detected')
    PI.write_rows(cur, p['rows'], rewrite_reason='krx_official')
    cur.execute(
        """UPDATE price_hold SET resolved_at = now(), resolution = %s
           WHERE ticker = %s AND resolved_at IS NULL""",
        (f"plan {p['plan']}: {dec.get('basis', '')} | events {p['events_applied']} | "
         f"g={p['g']:.6f} old_rescaled={p['rescale_old']}"[:500], t),
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--decisions', required=True)
    ap.add_argument('--end', default=None)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--plan', action='store_true')
    g.add_argument('--apply', action='store_true')
    ap.add_argument('--only', nargs='+', default=None)
    a = ap.parse_args()
    require_schema(PRICE_INGEST, who='resolve_price_hold')
    end = datetime.strptime(a.end, '%Y%m%d').date() if a.end else previous_session(K.today_kst())
    decisions = json.load(open(a.decisions, encoding='utf-8'))
    targets = a.only or sorted(decisions)
    with db_conn() as conn:
        cur = conn.cursor()
        for t in targets:
            p = plan_one(cur, t, decisions[t], end)
            print(json.dumps({k: v for k, v in p.items() if k != 'rows'}, default=str, ensure_ascii=False))
            if a.apply:
                apply_one(cur, p, decisions[t])
                # 연속성 재확인: 교체 후 9/11 행과 9/14 이후 첫 행의 축척이 같은 원천 기준으로 이어지는지
                cur.execute('SELECT close FROM price_history WHERE ticker = %s AND date = %s', (t, ANCHOR))
                ph911 = Decimal(cur.fetchone()[0])
                s = K.load_series(cur, t, ANCHOR, end)
                ev = _decide_events(s, sessions(ANCHOR, end), set(decisions[t].get('adjust', [])))
                adj911 = Decimal(str(K.adjust_series(s, ev)[0]['close']))
                if abs(adj911 / ph911 - 1) > TOL:
                    raise RuntimeError(f'{t}: 적용 후 9/11 연속성 불일치 {ph911} vs {adj911} — 롤백')
                print(f'  {t} 적용 완료 (9/11 {ph911} = KRX 수정 {adj911:.2f})')


if __name__ == '__main__':
    main()
