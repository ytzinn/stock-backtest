import json
from collections import Counter, defaultdict
from pathlib import Path
from scripts.pitfix import common as P
W = P.WORK
done = {}
for f in W.glob('s34_state*.json'): done.update(json.loads(f.read_text())['done'])
c = defaultdict(Counter)
for k, v in done.items():
    rt = k.split('|')[2]; st = v['status']
    if st == 'ok': st = 'ok(행 기록)' if v['updated'] else 'ok(기록 0행)'
    c[rt][st] += 1
cols = ['ok(행 기록)', 'ok(기록 0행)', 'skip_nonstandard', 'no_xbrl', 'no_entries', 'no_db', 'no_rcept']
print('| 보고서 | 대상 키 | ' + ' | '.join(cols) + ' | 기록 행 |'); print('|---|---:|' + '---:|' * (len(cols) + 1))
tot = Counter(); rows_tot = 0
for rt in ('FY', 'H1', 'Q1', 'Q3'):
    rows = sum(v['updated'] for k, v in done.items() if k.split('|')[2] == rt); rows_tot += rows
    print(f'| {rt} | {sum(c[rt].values())} | ' + ' | '.join(str(c[rt][x]) for x in cols) + f' | {rows} |'); tot.update(c[rt])
print(f'| 합계 | {sum(tot.values())} | ' + ' | '.join(str(tot[x]) for x in cols) + f' | {rows_tot} |')
L = Counter(); S = Counter()
for l in open(W / 'dart_calls.jsonl'):
    d = json.loads(l); L[(d['stage'], d['ep'])] += 1
    if d['status'] not in (None, '000', '013'): S[(d['stage'], d['status'])] += 1
print('\n| 단계 | 엔드포인트 | 호출 |'); print('|---|---|---:|')
for (s, e), n in sorted(L.items()): print(f'| {s} | {e} | {n} |')
print('| 합계 | | ' + str(sum(L.values())) + ' |')
print('비정상 status:', dict(S))
