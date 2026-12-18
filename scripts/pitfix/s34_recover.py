"""§3.4 원본값 복구: find_targets(4개 보고서, 재분류 후) → process_one(pit_reclassify, exclude=검증 미달 계정).

exclude: s34_validate.json 에서 보고서·계정별 일치율 < 99%(n≥20) 또는 n<20(근거 부족) 계정.
상태 s34_state.json (처리 키·결과) → 020 이면 즉시 중단, 재실행 시 남은 키부터.
"""
import sys, json, time
from collections import defaultdict
from pathlib import Path
from scripts.pitfix import common as P
from ingest.connection import get_connection
from ingest.dart_ingest import DartAPI, QuotaExceededError
from ingest import xbrl_historical_ingest as XH

V = json.loads((P.WORK / 's34_validate_v2.json').read_text())
allowed = defaultdict(set)
for k, v in V['by'].items():
    rt, a = k.split('|')
    if v['n'] >= 20 and v['rate'] >= 0.99: allowed[rt].add(a)
SH = next((a.split('=')[1] for a in sys.argv if a.startswith('--shard=')), '0/1')
SI, SN = map(int, SH.split('/'))
STATE = P.WORK / (f's34_state_s{SI}.json' if SN > 1 else 's34_state.json')
STD = {'FY': 12, 'H1': 6, 'Q1': 3, 'Q3': 9}
def std_key(cur, t, y, rt):
    """12월 결산 표준 키: fscl_month=12, 사업보고서 기간월 12 아닌 공시 없음, 키 공시 기간월 = 표준월만."""
    cur.execute("""SELECT s.fscl_month,
        EXISTS (SELECT 1 FROM disclosures d JOIN disclosure_periods p USING (rcept_no) WHERE d.ticker=s.ticker AND d.report_type='FY'
                AND p.period_month IS NOT NULL AND p.period_month<>12 AND COALESCE(d.report_nm,'') NOT LIKE '%%연장신고서%%'),
        (SELECT array_agg(DISTINCT p.period_month) FROM disclosures d JOIN disclosure_periods p USING (rcept_no)
          WHERE d.ticker=s.ticker AND d.year=%s AND d.report_type=%s AND COALESCE(d.report_nm,'') NOT LIKE '%%연장신고서%%')
        FROM stocks s WHERE s.ticker=%s""", (y, rt, t))
    r = cur.fetchone()
    return bool(r) and r[0] == 12 and not r[1] and r[2] is not None and set(r[2]) == {STD[rt]}

conn = get_connection(); print('GUARD', P.guard(conn), flush=True)
cur = conn.cursor(); targets = XH.find_targets(cur)
std_flags = {(t, y, rt): std_key(cur, t, y, rt) for t, y, rt in targets}; conn.close()
print('non-standard targets (복구 제외):', sum(1 for v in std_flags.values() if not v), flush=True)
print('targets', len(targets), {rt: sum(1 for x in targets if x[2] == rt) for rt in ('FY','H1','Q1','Q3')}, flush=True)
print('allowed', {k: sorted(v) for k, v in allowed.items()}, flush=True)
if '--count-only' in sys.argv: sys.exit(0)
state = json.loads(STATE.read_text()) if STATE.exists() else {'done': {}}
prior = {}
for f in P.WORK.glob('s34_state*.json'):
    if f != STATE: prior.update(json.loads(f.read_text())['done'])
dart = DartAPI(); led = P.Ledger('s34_recover'); led.wrap(XH_session := dart.session)
# 모든 계정 중 허용되지 않은 것 제외 (보고서별)
ALL = set(__import__('ingest.xbrl_mapper', fromlist=['x']).XBRL_TO_ACCOUNT.values())
try:
    for i, (t, y, rt) in enumerate(targets, 1):
        key = f'{t}|{y}|{rt}'
        if i % SN != SI: continue
        if key in state['done'] or key in prior: continue
        if not std_flags[(t, y, rt)]:
            state['done'][key] = {'status': 'skip_nonstandard', 'updated': 0}; continue
        excl = frozenset(ALL - allowed[rt])
        r = XH.process_one(dart, t, y, rt, rewrite_reason='pit_reclassify', exclude_accounts=excl)
        state['done'][key] = r
        time.sleep(0.12)
        if i % 100 == 0:
            STATE.write_text(json.dumps(state)); 
            c = defaultdict(int)
            for v in state['done'].values(): c[v['status']] += 1
            print(i, len(targets), dict(c), 'calls', led.n, flush=True)
except QuotaExceededError:
    print('QUOTA 020 — 재개 지점', key, 'calls', led.n, flush=True)
STATE.write_text(json.dumps(state))
c = defaultdict(int); u = 0
for v in state['done'].values(): c[v['status']] += 1; u += v['updated']
print('DONE', dict(c), 'rows_updated', u, 'calls', led.n)
