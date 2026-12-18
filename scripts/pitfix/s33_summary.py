import sys, json
from collections import Counter
from pathlib import Path
from scripts.pitfix import common as P
from ingest.connection import get_connection
from ingest.dart_ingest import _classify_disclosure
rows = [json.loads(l) for l in open(P.WORK / 's33_raw.jsonl')]
conn = get_connection(); print('GUARD', P.guard(conn)); cur = conn.cursor()
cur.execute("DROP TABLE IF EXISTS s33_inserted; CREATE TABLE s33_inserted (rcept_no TEXT PRIMARY KEY, ticker TEXT, rt TEXT, is_am BOOL, ext BOOL, kind TEXT)")
cur.execute("SELECT ticker, is_excluded FROM stocks"); exc = dict(cur.fetchall())
cur.execute("SELECT DISTINCT ticker, year, report_type FROM financials"); fk = set(cur.fetchall())
c = Counter()
for r in rows:
    cl = _classify_disclosure(r['report_nm'], None)
    from datetime import datetime
    from ingest.dart_ingest import disclosure_key_year
    d = datetime.strptime(r['rcept_dt'], '%Y%m%d').date()
    y = disclosure_key_year(_classify_disclosure(r['report_nm'], d), d)
    t = r['stock_code'].strip()
    kind = 'ext' if cl.is_extension else ('amend' if cl.is_amendment else 'orig')
    c[(cl.report_type, kind, 'excluded' if exc.get(t) else 'active', 'has_fin_key' if (t, y, cl.report_type) in fk else 'no_fin_key')] += 1
    cur.execute("INSERT INTO s33_inserted VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING", (r['rcept_no'], t, cl.report_type, cl.is_amendment, cl.is_extension, kind))
conn.commit()
print('| 보고서 | 종류 | 종목 상태 | financials 키 | 삽입 행 |'); print('|---|---|---|---|---:|')
for k, v in sorted(c.items(), key=lambda x: tuple(str(i) for i in x[0])): print('| ' + ' | '.join(map(str, k)) + f' | {v} |')
print('total', sum(c.values()))
