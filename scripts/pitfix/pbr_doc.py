"""양성 대조 5건: 원 공시(d 시점 최신 제출본) document.xml 의 '자본총계' 행 숫자에 새 해석기 값·진단 값이 있는가."""
import sys, json, re, zipfile, time
from pathlib import Path
from scripts.pitfix import common as P
from ingest.dart_ingest import DartAPI, DART_BASE
C = [('007340 FY2018', '20190329002701', 563528620692, 831709649971), ('033640 FY2018', '20190401004277', 140989989883, 161483209650),
     ('017800 FY2017', '20180402005092', 835277480788, 836331476322), ('053350 FY2016', None, 167826554751, 167826554751),
     ('010130 H1 2024', None, 9758998455963, 9758998455963)]
dart = DartAPI(); led = P.Ledger('pbr_doccheck'); led.wrap(dart.session)
DOC = P.WORK / 'doc_cache'; DOC.mkdir(exist_ok=True)
LAB = re.compile(r'자\s*본\s*총\s*계'); NUM = re.compile(r'\(?-?\d{1,3}(?:,\d{3})+\)?')
for nm, rno, newv, diagv in C:
    if rno is None: print(nm, '— 새 값 = 진단 값 (대조 생략)'); continue
    fp = DOC / f'{rno}.zip'
    if not fp.exists():
        fp.write_bytes(dart.session.get(f'{DART_BASE}/document.xml', params={'crtfc_key': dart.api_key, 'rcept_no': rno}, timeout=120).content); time.sleep(0.3)
    text = ''
    with zipfile.ZipFile(fp) as z:
        for n in z.namelist():
            b = z.read(n)
            for enc in ('utf-8', 'euc-kr', 'cp949'):
                try: text += b.decode(enc); break
                except UnicodeDecodeError: pass
    vals = []
    for m in LAB.finditer(text):
        seg = re.sub(r'<[^>]+>', ' ', text[m.end(): m.end() + 1500]); vals += NUM.findall(seg)[:4]
    def hit(v):
        for u, un in ((1, '원'), (1000, '천원'), (1_000_000, '백만원')):
            s = f'{int(round(v / u)):,}'
            if any(s == x.strip('()-') for x in vals): return un
        return None
    print(nm, rno, '자본총계 행 숫자(앞부분):', vals[:8], '| 새 해석기 값', f'{newv:,}', hit(newv), '| 진단 값', f'{diagv:,}', hit(diagv), '| 아무 곳에나 진단 값:', f'{diagv:,}' in text)
print('calls', led.n)
