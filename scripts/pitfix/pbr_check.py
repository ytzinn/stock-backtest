"""§5.4 양성 대조: 진단 §4-3 PBR 분모 5건 — 리밸런싱일 d 시점 자본총계가 d 시점 공시값으로 돌아오는가."""
import sys, json
from datetime import date
from pathlib import Path
from scripts.pitfix import common as P
from ingest.connection import get_connection
from backtest.data_access import load_pit_series
CASES = [('007340', 2018, 'FY', date(2019, 4, 3), 563528620692, 831709649971),
         ('033640', 2018, 'FY', date(2019, 4, 3), 141206415130, 161483209650),
         ('010130', 2024, 'H1', date(2024, 8, 20), 9484095551036, 9758998455963),
         ('017800', 2017, 'FY', date(2018, 4, 4), 835277480788, 836331476322),
         ('053350', 2016, 'FY', date(2017, 4, 5), 167776554751, 167826554751)]
conn = get_connection(); print('GUARD', P.guard(conn)); cur = conn.cursor()
def eff(rows, d):
    for fs, amt, orig, af, am in sorted(rows, key=lambda r: 0 if r[0] == 'CFS' else 1):
        if af > d: return 'not_available'
        if am is not None and am <= d: return float(amt)
        if am is not None and orig is None: return None
        if orig is not None: return float(orig)
        return float(amt)
    return 'no_row'
print('| 종목·키 | d | 패널(=종전 저장값) | d 시점 공시값 | 변경 전 로더 | 변경 후 로더 | amendment_from 전→후 | 판정 |')
print('|---|---|---:|---:|---:|---:|---|---|')
for t, y, rt, d, panel, truth in CASES:
    q = "SELECT fs_div, amount, original_amount, available_from, amendment_from FROM {} WHERE ticker=%s AND year=%s AND report_type=%s AND account_nm='자본총계'"
    cur.execute(q.format('b_financials_pit'), (t, y, rt)); b = cur.fetchall()
    cur.execute(q.format('financials_pit'), (t, y, rt)); a = cur.fetchall()
    sl = load_pit_series(conn, d, n_years=4, report_type=rt).get(t, [])
    # 로더 반환은 위치 리스트 — 해당 연도 dict 찾기: 가용 연도 중 y 의 위치
    cur.execute("SELECT DISTINCT year FROM financials_pit WHERE ticker=%s AND report_type=%s AND available_from<=%s ORDER BY 1 DESC", (t, rt, d))
    yrs = [r[0] for r in cur.fetchall()]
    real = sl[yrs.index(y)].get('자본총계') if y in yrs and yrs.index(y) < len(sl) else 'n/a'
    eb, ea = eff(b, d), eff(a, d)
    ok = 'PASS' if isinstance(real, float) and abs(real - truth) < 1000 else ('제외(원본 미상)' if real is None else 'FAIL')
    am = f"{b[0][4] if b else None}→{a[0][4] if a else None}"
    print(f'| {t} {rt}{y} | {d} | {panel:,} | {truth:,} | {eb if not isinstance(eb,float) else f"{eb:,.0f}"} | {real if not isinstance(real,float) else f"{real:,.0f}"} | {am} | {ok} |')
