import json
from collections import Counter, defaultdict
from pathlib import Path
from scripts.pitfix import common as P
W = P.WORK
import sys
st = json.loads((W / (sys.argv[1] if len(sys.argv) > 1 else 'b3_state.json')).read_text())
rows = st['rows']
V = ['해석오류', '진짜정정', '해석오류+정정', '판정불가']
def table(title, keyf, filt=lambda r: True):
    c = defaultdict(Counter)
    for r in rows:
        if filt(r): c[keyf(r)][r['verdict']] += 1
    print(f'\n### {title}\n| 구분 | 행 | ' + ' | '.join(V) + ' | 재추출 |'); print('|---|---:|' + '---:|' * (len(V) + 1))
    for k in sorted(c, key=lambda k: (-sum(c[k].values()), str(k))):
        re_ = sum(1 for r in rows if filt(r) and keyf(r) == k and r.get('reextract'))
        print(f'| {k} | {sum(c[k].values())} | ' + ' | '.join(str(c[k][v]) for v in V) + f' | {re_} |')
    tot = Counter(); [tot.update(c[k]) for k in c]
    print(f"| 합계 | {sum(tot.values())} | " + ' | '.join(str(tot[v]) for v in V) + f" | {sum(1 for r in rows if filt(r) and r.get('reextract'))} |")
print('행', len(rows), '키', len(st['done']))
table('자본총계 (기타 차이 378행) — 보고서별', lambda r: r['rt'], lambda r: r['kind'] == 'other' and r['acct'] == '자본총계')
table('기타 차이 1,035행 — 계정별', lambda r: r['acct'], lambda r: r['kind'] == 'other')
table('기타 차이 1,035행 — 보고서별', lambda r: r['rt'], lambda r: r['kind'] == 'other')
table('부호 반전 48행·반올림 52행', lambda r: (r['kind'], r['acct']), lambda r: r['kind'] != 'other')
print('\n판정불가 상태:', Counter((r['status'], r['acct'] if r['status'] == 'ok' else '') for r in rows if r['verdict'] == '판정불가').most_common(8))
print('12월 표준 아님(재추출 제외) 행:', sum(1 for r in rows if not r.get('std')))
