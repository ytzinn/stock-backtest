"""원 공시 문서(document.xml 캐시)에서 '자본총계'·'자본 총계' 행 바로 뒤 숫자들을 모아 P·O·A 와 대조. DART 호출 없음."""
import json, re, zipfile
from pathlib import Path
from scripts.pitfix import common as P
W = P.WORK
rows = json.loads((W / 'b3_doccheck.json').read_text())
LAB = re.compile(r'자\s*본\s*총\s*계')
NUM = re.compile(r'\(?-?\d{1,3}(?:,\d{3})+\)?')
def nums_after_label(text):
    out = set()
    for m in LAB.finditer(text):
        seg = re.sub(r'<[^>]+>', ' ', text[m.end(): m.end() + 1500])
        for n in NUM.findall(seg)[:6]:
            neg = n.startswith('(') or n.startswith('-')
            v = int(n.strip('()-').replace(',', ''))
            out.add(-v if neg else v)
    return out
def hit(vals, v):
    if v is None: return None
    for u, nm in ((1, '원'), (1000, '천원'), (1_000_000, '백만원')):
        if int(round(v / u)) in vals or -int(round(abs(v) / u)) in vals or int(round(abs(v) / u)) in vals: return nm
    return None
print('| 종목·키 | 판정 | P(원 공시 XBRL) | O(종전 original) | A(amount) | 자본총계 행에 P | O | A |'); print('|---|---|---:|---:|---:|---|---|---|')
agg = {}
for r in rows:
    fp = W / 'doc_cache' / f"{r['rcept']}.zip"; text = ''
    with zipfile.ZipFile(fp) as z:
        for n in z.namelist():
            b = z.read(n)
            for enc in ('utf-8', 'euc-kr', 'cp949'):
                try: text += b.decode(enc); break
                except UnicodeDecodeError: pass
    vals = nums_after_label(text)
    h = (hit(vals, r['P']), hit(vals, r['O']), hit(vals, r['A']))
    a = agg.setdefault(r['verdict'], [0, 0, 0, 0]); a[0] += 1; a[1] += bool(h[0]); a[2] += bool(h[1]); a[3] += bool(h[2])
    print(f"| {r['t']} {r['rt']}{r['y']} {r['fs']} | {r['verdict']} | {r['P']:,.0f} | {r['O']:,.0f} | {r['A']:,.0f} | {h[0] or '-'} | {h[1] or '-'} | {h[2] or '-'} |")
print('\n판정별 (n, P 있음, O 있음, A 있음):', agg)
