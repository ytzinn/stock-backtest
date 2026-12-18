"""§3.3 정정 공시 목록 완결성 보강 — 시장 전체 list.json(corp_code 생략, 3개월 창, pblntf_ty=A).

누락 rcept_no 만 삽입 (dart_ingest._upsert_disclosures — 신규 적재와 같은 분류). 기존 행 불변.
창별 상태를 s33_state.json 에 저장 → 020 이면 즉시 중단, 다음 실행이 끝난 창 뒤부터 재개.
"""
import sys, json, time
from datetime import date, timedelta
from pathlib import Path
from scripts.pitfix import common as P
from ingest.connection import get_connection
from ingest.dart_ingest import DartAPI, QuotaExceededError, _upsert_disclosures, _classify_disclosure

START, END = date(2016, 1, 1), date(2026, 8, 14)
STATE = P.WORK / 's33_state.json'
RAW = P.WORK / 's33_raw.jsonl'

def windows():
    d = START
    while d <= END:
        m = d.month + 3; y = d.year + (m - 1) // 12; m = (m - 1) % 12 + 1
        e = min(date(y, m, 1) - timedelta(days=1), END)
        yield d, e
        d = e + timedelta(days=1)

conn = get_connection(); print('GUARD', P.guard(conn), flush=True); conn.commit()
cur = conn.cursor()
cur.execute("SELECT ticker FROM stocks"); tickers = {r[0] for r in cur.fetchall()}
cur.execute("SELECT rcept_no FROM disclosures"); have = {r[0] for r in cur.fetchall()}
state = json.loads(STATE.read_text()) if STATE.exists() else {'done': {}}
dart = DartAPI(); led = P.Ledger('s33_listscan'); led.wrap(dart.session)
try:
    for bgn, end in windows():
        k = f'{bgn:%Y%m%d}-{end:%Y%m%d}'
        if k in state['done']:
            continue
        page, total_page, n_items, ins, ours = 1, 1, 0, 0, 0
        missing = []
        while page <= total_page:
            data = dart._get('list.json', {'bgn_de': f'{bgn:%Y%m%d}', 'end_de': f'{end:%Y%m%d}',
                                           'pblntf_ty': 'A', 'page_no': page, 'page_count': 100})
            total_page = int(data.get('total_page') or 0)
            for it in data.get('list', []):
                n_items += 1
                sc = (it.get('stock_code') or '').strip()
                if sc in tickers:
                    ours += 1
                    if it['rcept_no'] not in have and _classify_disclosure(it.get('report_nm', ''), None).report_type:
                        missing.append(it)
            page += 1
            time.sleep(0.08)
        by_t = {}
        for it in missing:
            by_t.setdefault(it['stock_code'].strip(), []).append(it)
        for t, its in by_t.items():
            _upsert_disclosures(cur, t, its)
            ins += len(its)
        with open(RAW, 'a') as f:
            for it in missing:
                f.write(json.dumps(it, ensure_ascii=False) + '\n')
        conn.commit()
        have.update(it['rcept_no'] for it in missing)
        state['done'][k] = {'pages': total_page, 'items': n_items, 'ours': ours, 'inserted': ins}
        STATE.write_text(json.dumps(state, indent=0))
        print(k, state['done'][k], 'calls', led.n, flush=True)
except QuotaExceededError:
    conn.rollback()
    print('QUOTA 020 — 중단. 재개 지점:', k, 'calls', led.n, flush=True)
    sys.exit(3)
print('DONE calls', led.n, 'inserted', sum(v['inserted'] for v in state['done'].values()))
