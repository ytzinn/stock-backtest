"""부록 A·§3.6 플래그 적용 결과: universe_gate_pit.flags 의 P06~P08 집계 + 19개 리밸런싱일 L0(게이트 통과) 도달."""
import sys, json
from datetime import date
from pathlib import Path
from scripts.pitfix import common as P
from ingest.connection import get_connection
from backtest.data_access import load_gate_passed_tickers
conn = get_connection(); print('GUARD', P.guard(conn)); cur = conn.cursor()
cur.execute("""SELECT report_type,
  count(*) FILTER (WHERE flags::text LIKE '%P08%') p08, count(*) FILTER (WHERE flags::text LIKE '%P07%') p07,
  count(*) FILTER (WHERE flags::text LIKE '%P06%') p06,
  count(*) FILTER (WHERE flags::text ~ 'P0[678]') any_, count(*) FILTER (WHERE flags::text ~ 'P0[678]' AND status='PASS') any_pass, count(*) keys
  FROM universe_gate_pit GROUP BY 1 ORDER BY 1""")
print('| 보고서 | P08 정적 비12월 | P07 메타 불일치 | P06 키 기간월 불일치 | 합집합 | 합집합 중 PASS | 전체 키 |'); print('|---|---:|---:|---:|---:|---:|---:|')
for r in cur.fetchall(): print('| ' + ' | '.join(map(str, r)) + ' |')
cur.execute("""SELECT count(DISTINCT ticker) FILTER (WHERE flags::text LIKE '%P08%'), count(DISTINCT ticker) FILTER (WHERE flags::text LIKE '%P07%'),
  count(DISTINCT ticker) FILTER (WHERE flags::text LIKE '%P06%'), count(DISTINCT ticker) FILTER (WHERE flags::text ~ 'P0[678]') FROM universe_gate_pit""")
print('종목 수 (P08, P07, P06, 합집합):', cur.fetchone())
cur.execute("SELECT f, count(*) FROM (SELECT jsonb_array_elements_text(flags) f FROM universe_gate_pit) x WHERE f LIKE 'P06%' GROUP BY 1 ORDER BY 2 DESC")
print('P06 기간월 분포:', cur.fetchall())
DATES = [('2016-04-05','FY'),('2017-04-05','FY'),('2017-08-18','H1'),('2018-04-04','FY'),('2018-08-20','H1'),('2019-04-03','FY'),
         ('2019-08-20','H1'),('2020-04-03','FY'),('2020-08-20','H1'),('2021-04-05','FY'),('2021-08-19','H1'),('2022-04-05','FY'),
         ('2022-08-18','H1'),('2023-04-05','FY'),('2023-08-18','H1'),('2024-04-03','FY'),('2024-08-20','H1'),('2025-04-03','FY'),('2025-08-20','H1')]
print('\n| 리밸런싱일 | 앵커 | L0 통과 | P08 | P07 | P06 | 합집합 |'); print('|---|---|---:|---:|---:|---:|---:|')
tot = [0]*5
for ds, rt in DATES:
    d = date.fromisoformat(ds); fy = d.year - 1 if rt == 'FY' else d.year
    L0 = load_gate_passed_tickers(conn, d, report_type=rt, fiscal_year=fy)
    cur.execute("SELECT ticker, flags::text FROM universe_gate_pit WHERE year=%s AND report_type=%s AND ticker = ANY(%s)", (fy, rt, L0))
    fl = dict(cur.fetchall())
    c = [len(L0), sum('P08' in fl.get(t,'') for t in L0), sum('P07' in fl.get(t,'') for t in L0), sum('P06' in fl.get(t,'') for t in L0),
         sum(any(p in fl.get(t,'') for p in ('P06','P07','P08')) for t in L0)]
    tot = [a+b for a,b in zip(tot,c)]
    print(f'| {ds} | {rt}{fy} | ' + ' | '.join(map(str,c)) + ' |')
print('| 합계 | | ' + ' | '.join(map(str,tot)) + ' |')
