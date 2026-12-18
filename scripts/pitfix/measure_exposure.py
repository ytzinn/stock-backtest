"""결정 2 측정 (2026-12-18 사용자 지시): 원본 미상으로 노출 제외되는 행의 영향 — 임시 DB 읽기 전용.

19개 리밸런싱일(SPEC15_T19 와 같은 날짜, 반기 캘린더)에 채택안 F_pbr_ma200(n=13) 파이프라인을 두 번 돌린다.
  A  = 현재 임시 DB (수정 후 financials_pit: amendment_from > d 이고 original_amount NULL 이면 계정 제외)
  B  = 반사실 — 같은 행의 original_amount 를 amount 로 채운 사본(스키마 pitfix_cf). "원본을 알았다면"의
       상한 대리값이다 (amount 는 정정 반영값이라 실제 원본과 다를 수 있다).
비교: 안정성 필터 판정(통과/탈락) 변화 종목-날짜, L3ᴿ 후보 변화, 보유(상위 13) 변화.
노출: 제외 행이 각 날짜의 안정성 입력(L_hard 통과)·L3ᴿ·보유 종목에 닿는 건수(계정별, 제외 사유별).
제외 사유: excluded_account(§3.4 검증 미달·근거부족 계정) / nonstandard_key(비12월 결산 키) / other(XBRL 없음 등).
기준: 보유 변화 > 10 이면 운영 적용하지 않는다 (사용자 지시).

    python -I -m scripts.pitfix.measure_exposure            # 결과: WORK/measure_exposure.json + 표 출력
"""
from scripts.pitfix import common as P

import json
import os
from collections import Counter, defaultdict
from datetime import date

import psycopg2

from backtest.ablation import ABLATION_CONFIGS, build_ablation_pipeline
from backtest.configs.schedule import get_schedule
from backtest.data_access import load_gate_passed_tickers, load_pit_series_ttm
from backtest.portfolio import build_portfolio
from ingest.connection import get_connection

T19 = {'2016-04-05', '2017-04-05', '2017-08-18', '2018-04-04', '2018-08-20', '2019-04-03', '2019-08-20',
       '2020-04-03', '2020-08-20', '2021-04-05', '2021-08-19', '2022-04-05', '2022-08-18', '2023-04-05',
       '2023-08-18', '2024-04-03', '2024-08-20', '2025-04-03', '2025-08-20'}
TAG = 'F_pbr_ma200'
N = 13
CF = 'pitfix_cf'


def conn_for(schema=None):
    c = psycopg2.connect(host=os.environ['DB_HOST'], port=int(os.environ['DB_PORT']), dbname=os.environ['DB_NAME'],
                         user=os.environ['DB_USER'], password=os.environ['DB_PASSWORD'],
                         options=f'-c search_path={schema},public' if schema else None)
    P.guard(c)
    return c


def prepare_cf():
    c = conn_for(); cur = c.cursor()
    cur.execute(f"DROP SCHEMA IF EXISTS {CF} CASCADE; CREATE SCHEMA {CF}")
    cur.execute(f"CREATE TABLE {CF}.financials_pit AS SELECT * FROM public.financials_pit")
    cur.execute(f"UPDATE {CF}.financials_pit SET original_amount = amount "
                f"WHERE amendment_from IS NOT NULL AND original_amount IS NULL")
    n = cur.rowcount
    cur.execute(f"CREATE INDEX ON {CF}.financials_pit (report_type, available_from)")
    cur.execute(f"CREATE INDEX ON {CF}.financials_pit (ticker, year, report_type)")
    c.commit(); c.close()
    return n


def run(conn, points):
    out = {}
    for rp in points:
        pipe = build_ablation_pipeline(TAG, ABLATION_CONFIGS[TAG], seed=None, n_stocks=N)
        gate = load_gate_passed_tickers(conn, rp.date, report_type=rp.report_type, fiscal_year=rp.fiscal_year)
        pit = load_pit_series_ttm(conn, rp.date, report_type=rp.report_type, fiscal_year=rp.fiscal_year)
        u = pipe.build_universe(gate, rp.date, pit, conn)
        cand = pipe.score_and_rank(u['universe'], rp.date, pit, conn)
        names = [getattr(f, 'stats_key', f.__class__.__name__) for f in pipe.filters]
        cur = list(gate); layers = {}
        for nm in names:
            rej = set(u['stats'][nm]['rejected']); layers[nm] = (list(cur), sorted(rej & set(cur)))
            cur = [t for t in cur if t not in rej]
        out[rp.date.isoformat()] = {
            'rt': rp.report_type, 'fy': rp.fiscal_year,
            'stab_in': layers['StabilityFilter'][0], 'stab_rej': layers['StabilityFilter'][1],
            'L3R': sorted(c['ticker'] for c in cand), 'hold': sorted(build_portfolio(cand, n_stocks=N)),
        }
        print(rp.date, rp.report_type, len(gate), len(out[rp.date.isoformat()]['L3R']), flush=True)
    return out


def exclusion_rows(conn):
    """제외 행 + 사유. allowed = s34_validate_v2.json 통과 계정."""
    V = json.loads((P.WORK / 's34_validate_v2.json').read_text())
    allowed = {tuple(k.split('|')) for k, v in V['by'].items() if v['n'] >= 20 and v['rate'] >= 0.99}
    done = {}
    for f in P.WORK.glob('s34_state*.json'):
        done.update(json.loads(f.read_text())['done'])
    cur = conn.cursor()
    cur.execute("""SELECT ticker, year, report_type, account_nm, available_from, amendment_from
                   FROM financials_pit WHERE amendment_from IS NOT NULL AND original_amount IS NULL""")
    rows = []
    for t, y, rt, a, af, am in cur.fetchall():
        st = done.get(f'{t}|{y}|{rt}', {}).get('status')
        why = ('nonstandard_key' if st == 'skip_nonstandard' else
               'excluded_account' if (rt, a) not in allowed else 'other')
        rows.append((t, y, rt, a, af, am, why))
    return rows


def main():
    c = conn_for(); print('GUARD', P.guard(c), flush=True)
    points = [p for p in get_schedule('SEMIANNUAL') if p.date.isoformat() in T19]
    assert len(points) == 19, len(points)
    filled = prepare_cf(); print('반사실 채움 행', filled, flush=True)
    A = run(c, points)
    B = run(conn_for(CF), points)
    ex = exclusion_rows(c)
    by_key = defaultdict(list)
    for r in ex:
        by_key[(r[0], r[1], r[2])].append(r)

    def touched(tickers, rp_d, rt, fy):
        d = date.fromisoformat(rp_d); hits = []
        keys = [(fy - k, rt) for k in range(3)] + ([(fy - 1, 'FY'), (fy - 2, 'FY')] if rt == 'H1' else [])
        for t in tickers:
            for y, r in keys:
                for row in by_key.get((t, y, r), []):
                    if row[4] <= d < row[5]:
                        hits.append(row)
        return hits

    exp = {lvl: Counter() for lvl in ('stab_in', 'L3R', 'hold')}
    exp_why = {lvl: Counter() for lvl in ('stab_in', 'L3R', 'hold')}
    per_date = []
    tot = Counter()
    for d, a in A.items():
        b = B[d]
        for lvl in exp:
            for row in touched(a[lvl], d, a['rt'], a['fy']):
                exp[lvl][row[3]] += 1; exp_why[lvl][(row[6], row[3])] += 1
        sa, sb = set(a['stab_rej']), set(b['stab_rej'])
        common = set(a['stab_in']) & set(b['stab_in'])
        pass2rej = len((sa - sb) & common)   # 결측 때문에 A 에서 탈락 (B 통과)
        rej2pass = len((sb - sa) & common)   # 결측 때문에 A 에서 통과 (B 탈락) — fail-open
        l3_add, l3_drop = len(set(a['L3R']) - set(b['L3R'])), len(set(b['L3R']) - set(a['L3R']))
        h_add, h_drop = sorted(set(a['hold']) - set(b['hold'])), sorted(set(b['hold']) - set(a['hold']))
        per_date.append((d, a['rt'] + str(a['fy']), len(a['stab_in']), pass2rej, rej2pass, l3_add, l3_drop,
                         len(h_add), h_add, h_drop))
        tot.update({'pass2rej': pass2rej, 'rej2pass': rej2pass, 'l3_add': l3_add, 'l3_drop': l3_drop,
                    'hold_changed': len(h_add)})
    res = {'cf_filled_rows': filled, 'per_date': per_date, 'tot': tot,
           'exposure': {k: dict(v) for k, v in exp.items()},
           'exposure_by_reason': {k: {f'{w}|{a}': n for (w, a), n in v.items()} for k, v in exp_why.items()},
           'excl_rows_by_reason': Counter(r[6] for r in ex), 'A': A, 'B': B}
    (P.WORK / 'measure_exposure.json').write_text(json.dumps(res, ensure_ascii=False, default=str))
    print('\n| 날짜 | 앵커 | 안정성 입력 | 통과→탈락 | 탈락→통과(fail-open) | L3ᴿ +A | L3ᴿ −A | 보유 교체 | A 에만 | B 에만 |')
    print('|---|---|---:|---:|---:|---:|---:|---:|---|---|')
    for r in per_date:
        print('| ' + ' | '.join(str(x) for x in r[:8]) + f' | {",".join(r[8])} | {",".join(r[9])} |')
    print('합계', dict(tot))
    for lvl in exp:
        print(f'\n노출 {lvl} (계정별 행-날짜):', exp[lvl].most_common())
        print(f'노출 {lvl} (사유|계정):', exp_why[lvl].most_common(12))
    print('제외 행 사유별:', res['excl_rows_by_reason'])
    print('판정:', '기준 초과(보유 변화 > 10) — 적용 금지' if tot['hold_changed'] > 10 else '기준 안(보유 변화 ≤ 10)')


if __name__ == '__main__':
    main()
