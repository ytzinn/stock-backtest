"""결정 4 (2026-12-19 사용자 승인): 진단 DIAG_PIT_FYH1 §4-3 실질 확인을 새 해석기로 재측정 — 읽기 전용.

진단 원 산출물(/tmp/diag_pit/api_verify2_a.json)이 사라져 표본을 진단 보고서 정의로 재구성한다.
  - 입력: 등록 산출물(BASELINES.json shadow_20260819) — 보유 F_pbr_ma200_n13_holdings.json, L3ᴿ panel_F_pbr_ma200_n13_L3R.parquet
    (~/stock-backtest-shadow/experiments, 파일 읽기만. 섀도우 DB 5436 은 쓰지 않는다)
  - A-2 노출 쌍 = (리밸런싱일 d, 종목, 소비 기간 키) 중: 수정 **전** 분류(백업 복원 DB prodpre_20261219)에서
    그 키 기간의 정정 공시가 다른 연도 키로 오분류돼 있고(접수 > d), 수정 전 로더가 d 에 amount 를 쓰던 키
  - 소비 키(진단 §4-3): FY 앵커 FY[y,y-1,y-2] / H1 앵커 H1[y..y-3]·FY[y-1..y-3]
  - L3ᴿ 표본 20쌍 = random.Random(20260927).sample(정렬된 L3ᴿ 노출 쌍, 20) — 진단의 추출 코드는 남아 있지 않아 같은 표본이라는 보장은 없다
측정: d 시점 최신 제출본(새 분류, 연장신고서 제외) XBRL 을 **종전 해석기(9571fbb)·새 해석기**로 각각 읽어 저장값(amount)과 비교,
      그리고 수정 후 운영 로더(financials_pit, PIT 규칙)가 d 에 돌려주는 값이 d 시점 XBRL(새 해석기) 과 같은지.

    PITFIX_TARGET=prod PITFIX_CONFIRM=backtest:5433 python -I scripts/pitfix/run.py diag4_remeasure
"""
from scripts.pitfix import common as P

import importlib.util
import json
import os
import random
import subprocess
import time
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import pandas as pd
import psycopg2

from ingest.dart_ingest import DartAPI, REPRT_CODE, _classify_disclosure, disclosure_key_year
from ingest.xbrl_historical_ingest import download_xbrl
from ingest.xbrl_mapper import auto_scale, parse_xbrl_zip, rounding_tolerance

SHADOW = Path.home() / 'stock-backtest-shadow' / 'experiments'
HOLD = SHADOW / 'ablation' / 'F_pbr_ma200_n13_holdings.json'
PANEL = SHADOW / 'panel' / 'panel_F_pbr_ma200_n13_L3R.parquet'
T19 = ['2016-04-05', '2017-04-05', '2017-08-18', '2018-04-04', '2018-08-20', '2019-04-03', '2019-08-20', '2020-04-03',
       '2020-08-20', '2021-04-05', '2021-08-19', '2022-04-05', '2022-08-18', '2023-04-05', '2023-08-18', '2024-04-03',
       '2024-08-20', '2025-04-03', '2025-08-20']
CACHE = P.WORK / 'xbrl_cache'; CACHE.mkdir(exist_ok=True)


def old_parser():
    src = subprocess.run(['git', 'show', '9571fbb:ingest/xbrl_mapper.py'], capture_output=True, text=True, check=True).stdout
    f = P.WORK / 'old_xbrl_mapper_9571fbb.py'; f.write_text(src)
    spec = importlib.util.spec_from_file_location('old_xbrl_mapper_9571fbb', f)
    m = importlib.util.module_from_spec(spec); __import__('sys').modules[spec.name] = m; spec.loader.exec_module(m)
    return m


def consumed(rt, fy):
    if rt == 'FY':
        return [(fy - k, 'FY') for k in range(3)]
    return [(fy - k, 'H1') for k in range(4)] + [(fy - k, 'FY') for k in (1, 2, 3)]


def main():
    prod = psycopg2.connect(host=os.environ.get('DB_HOST', 'localhost'), port=int(os.environ.get('DB_PORT', 5433)),
                            dbname=os.environ.get('DB_NAME', 'backtest'), user=os.environ.get('DB_USER', 'postgres'),
                            password=os.environ.get('DB_PASSWORD'), options='-c default_transaction_read_only=on')
    assert (prod.info.dbname, int(prod.info.port)) == ('backtest', 5433)
    pre = psycopg2.connect(host='127.0.0.1', port=5438, dbname='prodpre_20261219', user='postgres',
                           password=(Path.home() / '.ingest_work/pitfix/scratch_pw').read_text().strip(),
                           options='-c default_transaction_read_only=on')
    pc, qc = prod.cursor(), pre.cursor()
    print('read-only', prod.info.dbname, prod.info.port, '/ pre', pre.info.dbname, flush=True)

    hold = json.loads(HOLD.read_text())
    periods = hold['periods'] if isinstance(hold, dict) and 'periods' in hold else hold
    H = {p['rebalance_date']: [h['ticker'] for h in p['holdings']] for p in periods if p['rebalance_date'] in T19}
    pan = pd.read_parquet(PANEL)
    L = {d: sorted(g['ticker']) for d, g in pan[pan['rebalance_date'].isin(T19)].groupby('rebalance_date')}
    assert len(H) == 19 and len(L) == 19, (len(H), len(L))

    # 수정 전 공시: 오분류 정정 (새 분류 키 ≠ 종전 year)
    tick = sorted({t for v in L.values() for t in v} | {t for v in H.values() for t in v})
    qc.execute("SELECT ticker, rcept_no, rcept_dt, report_nm, year, report_type FROM disclosures WHERE ticker = ANY(%s)", (tick,))
    mis = defaultdict(list)
    for t, rno, rdt, nm, oy, ort in qc.fetchall():
        c = _classify_disclosure(nm or '', rdt)
        if not c.is_amendment or c.is_extension or not c.report_type:
            continue
        ny = disclosure_key_year(c, rdt)
        if (ny, c.report_type) != (oy, ort):
            mis[(t, ny, c.report_type)].append(rdt)

    def old_eff_is_amount(t, y, rt, d):
        qc.execute("""SELECT available_from, amendment_from FROM financials_pit WHERE ticker=%s AND year=%s AND report_type=%s
                      ORDER BY CASE fs_div WHEN 'CFS' THEN 1 ELSE 2 END LIMIT 1""", (t, y, rt))
        r = qc.fetchone()
        return r is not None and r[0] <= d and (r[1] is None or r[1] <= d)

    def exposed(d_s, tickers):
        d = date.fromisoformat(d_s); rt = 'FY' if d.month == 4 else 'H1'; fy = d.year - 1 if rt == 'FY' else d.year
        out = []
        for t in tickers:
            for y, r in consumed(rt, fy):
                if any(x > d for x in mis.get((t, y, r), [])) and old_eff_is_amount(t, y, r, d):
                    out.append((d_s, t, y, r))
        return out

    hold_pairs = sorted(p for d, ts in H.items() for p in exposed(d, ts))
    l3r_pairs = sorted(p for d, ts in L.items() for p in exposed(d, ts))
    l3r_sample = random.Random(20260927).sample(l3r_pairs, min(20, len(l3r_pairs)))
    print('보유 노출 쌍', len(hold_pairs), '종목-날짜', len({p[:2] for p in hold_pairs}),
          '/ L3ᴿ 노출 쌍', len(l3r_pairs), '종목-날짜', len({p[:2] for p in l3r_pairs}), flush=True)

    OLD = old_parser()
    dart = DartAPI(); led = P.Ledger('diag4'); led.wrap(dart.session)

    def measure(pair):
        d_s, t, y, rt = pair; d = date.fromisoformat(d_s)
        pc.execute("""SELECT rcept_no FROM disclosures WHERE ticker=%s AND year=%s AND report_type=%s AND rcept_dt <= %s
                      AND COALESCE(report_nm,'') NOT LIKE '%%연장신고서%%' ORDER BY rcept_dt DESC, rcept_no DESC LIMIT 1""", (t, y, rt, d))
        r = pc.fetchone()
        if not r:
            return dict(pair=pair, status='no_filing')
        rno = r[0]; zp = CACHE / f'{rno}.zip'
        z = zp.read_bytes() if zp.exists() else download_xbrl(dart.session, dart.api_key, rno, REPRT_CODE[rt])
        if z and not zp.exists():
            zp.write_bytes(z); time.sleep(0.2)
        pc.execute("""SELECT DISTINCT ON (account_nm) account_nm, fs_div, amount::float8, original_amount::float8, available_from, amendment_from
                      FROM financials_pit WHERE ticker=%s AND year=%s AND report_type=%s
                      ORDER BY account_nm, CASE fs_div WHEN 'CFS' THEN 1 ELSE 2 END""", (t, y, rt))
        rows = {a: (fs, amt, orig, af, am) for a, fs, amt, orig, af, am in pc.fetchall()}
        db = {(a, v[0]): v[1] for a, v in rows.items() if v[1] is not None}
        if not z:
            return dict(pair=pair, rcept=rno, status='no_xbrl')
        res = dict(pair=pair, rcept=rno, status='ok')
        for tag, ents in (('old', [e for e in OLD.parse_xbrl_zip(z) if e.period_type == 'current']),
                          ('new', [e for e in parse_xbrl_zip(z, report_type=rt) if e.period_type == 'current'])):
            if not ents:
                res[tag] = 'parse_fail'; continue
            sc = auto_scale(ents, db); diff = []; n = 0; got = {}
            for e in ents:
                a = db.get((e.account_nm, e.fs_div))
                if a is None: continue
                n += 1; v = e.amount / sc; got[e.account_nm] = (v, rounding_tolerance(e.decimals, sc))
                if abs(v - a) > rounding_tolerance(e.decimals, sc):
                    diff.append((e.account_nm, a, v))
            res[tag] = {'n': n, 'diff': diff}
            if tag == 'new':
                # 수정 후 로더(d 시점 PIT 규칙)가 d 시점 제출본 값(새 해석기)을 돌려주는가 — 다른 계정만
                chk = []
                for acct, a, v in diff:
                    fs, amt, orig, af, am = rows[acct]
                    eff = (None if af > d else amt if (am is not None and am <= d) else None if (am is not None and orig is None)
                           else orig if orig is not None else amt)
                    chk.append((acct, eff, v, 'match' if eff is not None and abs(eff - v) <= got[acct][1]
                                else 'excluded' if eff is None else 'mismatch'))
                res['after_fix'] = chk
        return res

    out = {'hold': [measure(p) for p in hold_pairs], 'l3r_sample': [measure(p) for p in l3r_sample],
           'n_hold_pairs': len(hold_pairs), 'n_l3r_pairs': len(l3r_pairs), 'calls': led.n,
           'inputs': {'holdings': str(HOLD), 'panel': str(PANEL)}}
    (P.WORK / 'diag4_remeasure.json').write_text(json.dumps(out, ensure_ascii=False, default=str))

    def summ(name, rs):
        c = Counter()
        for r in rs:
            if r['status'] != 'ok': c[r['status']] += 1; continue
            for tag in ('old', 'new'):
                v = r[tag]
                c[f'{tag}:' + ('parse_fail' if v == 'parse_fail' else 'diff' if v['diff'] else 'same')] += 1
            for _, _, _, s in r.get('after_fix', []):
                c[f'after_fix:{s}'] += 1
        print(name, len(rs), dict(sorted(c.items())))
    summ('보유', out['hold']); summ('L3ᴿ 표본', out['l3r_sample'])
    print('calls', led.n)
    for r in out['hold'] + out['l3r_sample']:
        if r['status'] == 'ok' and isinstance(r['new'], dict) and r['new']['diff']:
            print('NEW-DIFF', r['pair'], r['rcept'], [(a, round(x), round(v)) for a, x, v in r['new']['diff'][:4]], r.get('after_fix'))


if __name__ == '__main__':
    main()
