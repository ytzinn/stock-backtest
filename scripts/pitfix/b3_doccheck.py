"""부록 B.3-3 원문 대조 표본: 자본총계 판정 행 중 해석오류·진짜정정 각 N건 → 원 공시 document.xml 본문에서
P(원 공시 XBRL 값)·O(저장 original_amount)·A(amount) 가 원/천원/백만원 표기로 나오는지 찾는다. 읽기만."""
import sys, json, io, zipfile, re, random, time
from pathlib import Path
from scripts.pitfix import common as P
from ingest.dart_ingest import DartAPI, DART_BASE, QuotaExceededError
N = int(sys.argv[1]) if len(sys.argv) > 1 else 10
st = json.loads((P.WORK / 'b3_state.json').read_text())
rows = [r for r in st['rows'] if r['acct'] == '자본총계' and r['kind'] == 'other']
rng = random.Random(20261217)
pick = []
for v in ('해석오류', '진짜정정', '해석오류+정정'):
    c = [r for r in rows if r['verdict'] == v]; rng.shuffle(c); pick += c[:N]
dart = DartAPI(); led = P.Ledger('b3_doccheck'); led.wrap(dart.session)
DOC = P.WORK / 'doc_cache'; DOC.mkdir(exist_ok=True)
def found(text, v):
    if v is None: return None
    for u, nm in ((1, '원'), (1000, '천원'), (1_000_000, '백만원')):
        s = f'{int(round(abs(v) / u)):,}'
        if len(s) >= 5 and s in text: return nm
    return None
out = []
try:
    for r in pick:
        fp = DOC / f"{r['rcept']}.zip"
        if not fp.exists():
            resp = dart.session.get(f'{DART_BASE}/document.xml', params={'crtfc_key': dart.api_key, 'rcept_no': r['rcept']}, timeout=120)
            if 'json' in resp.headers.get('Content-Type', '') or 'xml' in resp.headers.get('Content-Type', '') and resp.content[:2] != b'PK':
                if b'020' in resp.content[:300]: raise QuotaExceededError('020')
            fp.write_bytes(resp.content); time.sleep(0.3)
        text = ''
        try:
            with zipfile.ZipFile(fp) as z:
                for n in z.namelist():
                    b = z.read(n)
                    for enc in ('utf-8', 'euc-kr', 'cp949'):
                        try: text += b.decode(enc); break
                        except UnicodeDecodeError: pass
        except zipfile.BadZipFile:
            text = ''
        out.append(dict(t=r['t'], y=r['y'], rt=r['rt'], fs=r['fs'], rcept=r['rcept'], verdict=r['verdict'],
                        P=r['P'], O=r['O'], A=r['A'], doc_ok=bool(text),
                        P_in_doc=found(text, r['P']), O_in_doc=found(text, r['O']), A_in_doc=found(text, r['A'])))
        print(json.dumps(out[-1], ensure_ascii=False), flush=True)
except QuotaExceededError:
    print('QUOTA 020', 'calls', led.n)
(P.WORK / 'b3_doccheck.json').write_text(json.dumps(out, ensure_ascii=False, indent=0))
print('calls', led.n)
