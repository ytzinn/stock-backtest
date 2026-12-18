"""부록 B.3-3·4: 원본 ≠ 정정 행(변경 전 읽힘 1,135행 = b2_rows)을 원 공시 XBRL(수정 해석기)로 판정.

원 공시 = 재분류 후 기간 키의 최초 비정정 공시 (xbrl_historical_ingest.get_original_rcept_no).
판정 (P = 원 공시 XBRL 당기값, O = 저장 original_amount, A = amount, 허용 오차 = XBRL decimals):
  해석오류        P≈A, P≉O  — 정정은 이 계정 값을 바꾸지 않았고 O 는 해석기 오류
  진짜정정        P≈O, P≉A
  해석오류+정정   P≉O, P≉A  — O 도 틀렸고 정정도 값을 바꿈 (원본 = P)
  판정불가        P 없음 (XBRL 없음·계정 없음)
--apply: 해석오류·해석오류+정정 칸만 original_amount 재추출 (update_original_amounts(only_cells), pit_reclassify).
순서: 자본총계(other) → 나머지 other → sign → round. 020 이면 중단, 상태 파일로 재개.
"""
import sys, json, time
from collections import defaultdict
from pathlib import Path
from scripts.pitfix import common as P
from ingest.connection import get_connection
from ingest.dart_ingest import DartAPI, QuotaExceededError, REPRT_CODE
from ingest.xbrl_historical_ingest import download_xbrl, load_db_amounts, get_original_rcept_no, update_original_amounts
from ingest.xbrl_mapper import parse_xbrl_zip, auto_scale, rounding_tolerance

APPLY = '--apply' in sys.argv
_V = json.loads((P.WORK / 's34_validate_v2.json').read_text())
ALLOWED = {tuple(k.split('|')) for k, v in _V['by'].items() if v['n'] >= 20 and v['rate'] >= 0.99}
TABLE = next((a.split('=')[1] for a in sys.argv if a.startswith('--table=')), 'b2_rows')
STATE = P.WORK / ('b3_state.json' if TABLE == 'b2_rows' else f'b3_state_{TABLE}.json')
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

CACHE = P.WORK / 'xbrl_cache'; CACHE.mkdir(exist_ok=True)
conn = get_connection(); print('GUARD', P.guard(conn), flush=True); conn.commit(); cur = conn.cursor()
cur.execute(f"""SELECT ticker, year, report_type, fs_div, account_nm, amount::float8, original_amount::float8, kind
               FROM {TABLE} ORDER BY (kind='other' AND account_nm='자본총계') DESC, (kind='other') DESC, kind='sign' DESC,
                        ticker, year, report_type, fs_div, account_nm""")
rows = cur.fetchall()
keys, by_key = [], defaultdict(list)
for r in rows:
    k = r[:3]
    if k not in by_key: keys.append(k)
    by_key[k].append(r)
state = json.loads(STATE.read_text()) if STATE.exists() else {'done': [], 'rows': []}
done = {tuple(x) for x in state['done']}
dart = DartAPI(); led = P.Ledger('b3_judge' if TABLE == 'b2_rows' else 'b3x_judge'); led.wrap(dart.session)
try:
    for i, k in enumerate(keys, 1):
        if tuple(k) in done: continue
        t, y, rt = k
        rno = get_original_rcept_no(cur, t, y, rt)
        db = load_db_amounts(cur, t, y, rt)
        ents, sc, st = [], 1, 'no_rcept'
        if rno:
            zp = CACHE / f'{rno}.zip'
            z = zp.read_bytes() if zp.exists() else download_xbrl(dart.session, dart.api_key, rno, REPRT_CODE[rt])
            if z and not zp.exists(): zp.write_bytes(z); time.sleep(0.15)
            st = 'no_xbrl'
            if z:
                ents = [e for e in parse_xbrl_zip(z, report_type=rt) if e.period_type == 'current']
                st = 'ok' if ents else 'no_entries'
                if ents: sc = auto_scale(ents, db)
        got = {(e.fs_div, e.account_nm): e for e in ents}
        fix = set(); kstd = std_key(cur, t, y, rt)
        for (t_, y_, rt_, fs, acct, A, O, kind) in by_key[k]:
            e = got.get((fs, acct))
            if e is None:
                v = '판정불가'; Pv = None; tol = None
            else:
                Pv = e.amount / sc; tol = rounding_tolerance(e.decimals, sc)
                pa, po = abs(Pv - A) <= tol, abs(Pv - O) <= tol
                v = '해석오류' if pa and not po else '진짜정정' if po and not pa else \
                    '해석오류' if pa and po else '해석오류+정정'
                if v in ('해석오류', '해석오류+정정') and (rt, acct) in ALLOWED and kstd: fix.add((fs, acct))
            state['rows'].append(dict(t=t, y=y, rt=rt, fs=fs, acct=acct, kind=kind, A=A, O=O, P=Pv, tol=tol,
                                      verdict=v, rcept=rno, status=st, std=kstd, local=e.xbrl_local if e else None,
                                      reextract=((fs, acct) in fix) and APPLY))
        if APPLY and fix:
            n = update_original_amounts(cur, t, y, rt, ents, db, sc, rno, rewrite_reason='pit_reclassify', only_cells=fix)
            P.guard(conn); conn.commit()
        state['done'].append(list(k))
        if i % 25 == 0:
            STATE.write_text(json.dumps(state, ensure_ascii=False)); print(i, len(keys), 'calls', led.n, flush=True)
except QuotaExceededError:
    conn.rollback(); print('QUOTA 020 — 재개 지점 key', k, 'calls', led.n, flush=True)
STATE.write_text(json.dumps(state, ensure_ascii=False))
print('DONE keys', len(state['done']), '/', len(keys), 'calls', led.n)
