"""§3.4 선행 조건: 정정이 없는 키에서 xbrl_mapper(수정본) 당기값 대 financials.amount 일치율.

표본: 보고서 종류별 N 키 (seed 20261217, 연도 층화), 키의 공시가 비정정 1건뿐(연장신고서 제외)·정정 0건.
판정: 보고서·계정별 일치율 ≥ 99% (사전 지정, 설계서 v1 §3.4). 미달 계정은 복구 제외 목록.
일치 = |XBRL/scale − amount| ≤ rounding_tolerance(decimals, scale). 읽기만 (DB 쓰기 없음).
"""
import sys, json, random, time
from collections import defaultdict
from pathlib import Path
from scripts.pitfix import common as P
from ingest.connection import get_connection
from ingest.dart_ingest import DartAPI, QuotaExceededError, REPRT_CODE
from ingest.xbrl_historical_ingest import download_xbrl, load_db_amounts
from ingest.xbrl_mapper import parse_xbrl_zip, auto_scale, rounding_tolerance

N = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 120
OUT = P.WORK / ('s34_validate.json' if '--v2' not in sys.argv else 's34_validate_v2.json')
CACHE = P.WORK / 'xbrl_cache'; CACHE.mkdir(exist_ok=True)
STD = {'FY': 12, 'H1': 6, 'Q1': 3, 'Q3': 9}
conn = get_connection(); print('GUARD', P.guard(conn), flush=True); cur = conn.cursor()
cur.execute("""
  WITH k AS (
    SELECT d.ticker, d.year, d.report_type,
           count(*) FILTER (WHERE NOT d.is_amendment) n_orig,
           count(*) FILTER (WHERE d.is_amendment) n_am,
           min(d.rcept_no) FILTER (WHERE NOT d.is_amendment) rno
    FROM disclosures d
    WHERE COALESCE(d.report_nm,'') NOT LIKE '%연장신고서%' AND d.year BETWEEN 2016 AND 2026
    GROUP BY 1,2,3)
  SELECT k.ticker, k.year, k.report_type, k.rno FROM k
  WHERE n_orig = 1 AND n_am = 0
    AND EXISTS (SELECT 1 FROM financials f WHERE f.ticker=k.ticker AND f.year=k.year AND f.report_type=k.report_type)
  ORDER BY 1,2,3""")
pool = defaultdict(list)
for t, y, rt, rno in cur.fetchall():
    pool[rt].append((t, y, rt, rno))
rng = random.Random(20261217)
sample = []
for rt in ('FY', 'H1', 'Q1', 'Q3'):
    by_y = defaultdict(list)
    for x in pool[rt]:
        by_y[x[1]].append(x)
    ys = sorted(by_y); picks = []
    while len(picks) < N and any(by_y.values()):
        for y in ys:
            if by_y[y] and len(picks) < N:
                picks.append(by_y[y].pop(rng.randrange(len(by_y[y]))))
    sample += picks
print('pool', {k: len(v) for k, v in pool.items()}, 'sample', len(sample), flush=True)
dart = DartAPI(); led = P.Ledger('s34_validate'); led.wrap(dart.session)
stat = defaultdict(lambda: [0, 0]); stat_std = defaultdict(lambda: [0, 0]); det = []; status = defaultdict(int)
cur.execute("SELECT ticker, fscl_month FROM stocks"); FSCL = dict(cur.fetchall())
cur.execute('''SELECT DISTINCT d.ticker FROM disclosures d JOIN disclosure_periods p USING (rcept_no)
               WHERE d.report_type='FY' AND p.period_month IS NOT NULL AND p.period_month <> 12
                 AND COALESCE(d.report_nm,'') NOT LIKE '%연장신고서%' ''')
NON12_FY = {r[0] for r in cur.fetchall()}
def is_std(t, y, rt, rno):
    cur.execute("SELECT period_month FROM disclosure_periods WHERE rcept_no=%s", (rno,))
    r = cur.fetchone()
    return FSCL.get(t) == 12 and t not in NON12_FY and r is not None and r[0] == STD[rt]
try:
    for i, (t, y, rt, rno) in enumerate(sample, 1):
        db = load_db_amounts(cur, t, y, rt)
        zp = CACHE / f'{rno}.zip'
        if zp.exists(): z = zp.read_bytes()
        else:
            z = download_xbrl(dart.session, dart.api_key, rno, REPRT_CODE[rt]); time.sleep(0.15)
            if z: zp.write_bytes(z)
        std = is_std(t, y, rt, rno)
        if not z:
            status['no_xbrl'] += 1; continue
        ents = [e for e in parse_xbrl_zip(z, report_type=rt) if e.period_type == 'current']
        if not ents:
            status['no_entries'] += 1; continue
        sc = auto_scale(ents, db); status['ok'] += 1
        for e in ents:
            a = db.get((e.account_nm, e.fs_div))
            if a is None:
                continue
            ok = abs(e.amount / sc - a) <= rounding_tolerance(e.decimals, sc)
            s = stat[(rt, e.account_nm)]; s[0] += 1; s[1] += ok
            if std:
                s2 = stat_std[(rt, e.account_nm)]; s2[0] += 1; s2[1] += ok
            if not ok:
                det.append(dict(std=std, t=t, y=y, rt=rt, rno=rno, acct=e.account_nm, fs=e.fs_div, xbrl=e.amount / sc,
                                db=a, local=e.xbrl_local, dec=e.decimals, scale=sc))
        if i % 50 == 0:
            print(i, dict(status), 'calls', led.n, flush=True)
except QuotaExceededError:
    print('QUOTA 020 at', i, 'calls', led.n, flush=True)
res = {f'{rt}|{a}': {'n': n, 'match': m, 'rate': m / n} for (rt, a), (n, m) in sorted(stat.items())}
res_std = {f'{rt}|{a}': {'n': n, 'match': m, 'rate': m / n} for (rt, a), (n, m) in sorted(stat_std.items())}
OUT.write_text(json.dumps({'status': status, 'by_all': res, 'by': res_std, 'mismatch': det, 'calls': led.n}, ensure_ascii=False, indent=0))
print('DONE status', dict(status), 'calls', led.n)
print('| 보고서|계정 | 전체 n | 전체 일치 | 전체 비율 | 12월표준 n | 일치 | 비율 | 판정(12월표준, ≥99%·n≥20) |')
for k, v in res.items():
    w = res_std.get(k, {'n': 0, 'match': 0, 'rate': 0})
    verdict = '근거부족' if w['n'] < 20 else ('통과' if w['rate'] >= 0.99 else '미달')
    print(f"| {k} | {v['n']} | {v['match']} | {v['rate']:.3f} | {w['n']} | {w['match']} | {w['rate']:.3f} | {verdict} |")
