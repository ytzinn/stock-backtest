"""정책 메모 측정 (2026-12-19 사용자 지시 4): 안정성 필터 결측 처리 선택지별 보유·L3ᴿ 영향 — 임시 DB 읽기 전용.

코드(backtest/)는 바꾸지 않는다. 측정 안에서만 `_financial_stability_filter` 를 감싼다.
  O0 현행        — CURRENT_INSUFFICIENT_POLICY (R1·R2·R5·R6 판정 불가 = pass, R3·R4 = reject)
  O1 판정불가=탈락 — R1·R2·R5·R6 판정 불가도 reject
  O2 일부 결측 승격 — 당기 키의 차입 계정 중 '원본 미상으로 제외된' 것이 있으면 R2 를 판정 불가로 보고 reject
                   (데이터로 식별 가능한 일부 결측은 이것뿐이다. 회사가 원래 일부 계정만 공시한 경우와는 구분 불가)
  O3 O1 + O2
19개 리밸런싱일, F_pbr_ma200 n=13. 기준선 대비: 안정성 탈락 수, L3ᴿ 크기·변화, 보유 교체 수.

    python -I scripts/pitfix/run.py measure_policy      # 결과: WORK/measure_policy.json
"""
from scripts.pitfix import common as P

import json
from datetime import date

from backtest.ablation import ABLATION_CONFIGS, build_ablation_pipeline
from backtest.configs.schedule import get_schedule
from backtest.data_access import load_gate_passed_tickers, load_pit_series_ttm
from backtest.filters import stability_filter as SF
from backtest.portfolio import build_portfolio
from ingest.connection import get_connection

from scripts.pitfix.measure_exposure import T19, TAG, N

BORROW = (*SF._BORROW_SPLIT, *SF._LEASE_SPLIT, SF._LEASE_TOTAL) if hasattr(SF, '_LEASE_TOTAL') else SF._COVERAGE_BORROW_KEYS
ORIG = SF._financial_stability_filter
STATE = {'opt': 'O0', 'excl_borrow': {}}


def wrapped(ticker, rebalance_date, pit0, pit1, pit2, r2_exception, active_rules, *, on_insufficient, insufficient_out=None):
    opt = STATE['opt']
    pol = dict(on_insufficient)
    if opt in ('O1', 'O3'):
        for r in ('R1', 'R2', 'R5', 'R6'):
            pol[r] = 'reject'
    if opt in ('O2', 'O3') and ticker in STATE['excl_borrow']:
        pit0 = {k: v for k, v in pit0.items() if k not in BORROW}   # 차입 계정 전무 → R2 판정 불가
        pol['R2'] = 'reject'
    return ORIG(ticker, rebalance_date, pit0, pit1, pit2, r2_exception, active_rules,
                on_insufficient=pol, insufficient_out=insufficient_out)


def excluded_borrow(cur, d, rt, fy):
    cur.execute("""SELECT DISTINCT ticker FROM financials_pit
                   WHERE year=%s AND report_type=%s AND account_nm = ANY(%s)
                     AND amendment_from > %s AND original_amount IS NULL AND available_from <= %s""",
                (fy, rt, list(BORROW), d, d))
    return {r[0] for r in cur.fetchall()}


def main():
    conn = get_connection(); print('GUARD', P.guard(conn), flush=True)
    SF._financial_stability_filter = wrapped
    points = [p for p in get_schedule('SEMIANNUAL') if p.date.isoformat() in T19]
    res = {}
    for rp in points:
        gate = load_gate_passed_tickers(conn, rp.date, report_type=rp.report_type, fiscal_year=rp.fiscal_year)
        pit = load_pit_series_ttm(conn, rp.date, report_type=rp.report_type, fiscal_year=rp.fiscal_year)
        STATE['excl_borrow'] = excluded_borrow(conn.cursor(), rp.date, rp.report_type, rp.fiscal_year)
        day = {'n_excl_borrow': len(STATE['excl_borrow'])}
        for opt in ('O0', 'O1', 'O2', 'O3'):
            STATE['opt'] = opt
            pipe = build_ablation_pipeline(TAG, ABLATION_CONFIGS[TAG], seed=None, n_stocks=N)
            u = pipe.build_universe(gate, rp.date, pit, conn)
            cand = pipe.score_and_rank(u['universe'], rp.date, pit, conn)
            day[opt] = {'stab_rej': len(u['stats']['StabilityFilter']['rejected']),
                        'L3R': sorted(c['ticker'] for c in cand),
                        'hold': sorted(build_portfolio(cand, n_stocks=N))}
        res[rp.date.isoformat()] = day
        print(rp.date, {o: (day[o]['stab_rej'], len(day[o]['L3R'])) for o in ('O0', 'O1', 'O2', 'O3')}, flush=True)
    (P.WORK / 'measure_policy.json').write_text(json.dumps(res, ensure_ascii=False))
    print('\n| 날짜 | 제외 차입 키 | ' + ' | '.join(f'{o} 탈락 | {o} L3ᴿ | {o} 보유교체' for o in ('O0', 'O1', 'O2', 'O3')) + ' |')
    tot = {o: [0, 0, 0, 0] for o in ('O0', 'O1', 'O2', 'O3')}
    for d, day in res.items():
        b = day['O0']; cells = []
        for o in ('O0', 'O1', 'O2', 'O3'):
            x = day[o]; rep = len(set(x['hold']) - set(b['hold'])); l3d = len(set(b['L3R']) ^ set(x['L3R']))
            cells.append(f"{x['stab_rej']} | {len(x['L3R'])} | {rep}")
            t = tot[o]; t[0] += x['stab_rej']; t[1] += len(x['L3R']); t[2] += rep; t[3] += l3d
        print(f"| {d} | {day['n_excl_borrow']} | " + ' | '.join(cells) + ' |')
    for o, t in tot.items():
        print(f'{o}: 안정성 탈락 합 {t[0]}, L3ᴿ 합 {t[1]}, L3ᴿ 대칭차 합 {t[3]}, 보유 교체 합 {t[2]} (O0 대비)')


if __name__ == '__main__':
    main()
