"""
PIT-A·PIT-B 수정 통합 계약 (설계서 `docs/설계/DESIGN_PIT_AB_fix_v1.md` §5.2). 합성 PG 5434+.

**깨지면 수정이 틀린 것이다.** 공시는 실제 적재 함수(dart_ingest._upsert_disclosures)로
넣는다 — 분류 규칙을 테스트가 흉내 내지 않게.

  - resolve_dates: 오분류되던 정정이 섞인 묶음 → 올바른 키에 amendment_from (FY·H1·Q1·Q3)
  - 연장신고서는 available_from·amendment_from 에 들어가지 않는다
  - source_rcept_no = 비정정 최초 공시
  - 기존 행 재분류(scripts.pit_reclassify_disclosures) 후 resolve_dates 가 새 규칙과 같다
  - build_financials_pit → load_pit_series: 정정 전·후 원본값/정정값, 원본 미상 시 제외
  - 게이트 _load_amendment_from / status_amended 전환 경계 (load_gate_passed_tickers)
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, timedelta

import pytest

from backtest.data_access import load_gate_passed_tickers, load_pit_series
from ingest import dq_gate, pit_loader
from ingest.dart_ingest import _upsert_disclosures
from ingest.pit_loader import resolve_dates, source_rcept_no

pytestmark = pytest.mark.integration

R = 'pit_reclassify'


def _disc(conn, ticker, rows):
    """rows: (rcept_no, report_nm, 'YYYYMMDD')"""
    with conn.cursor() as cur:
        _upsert_disclosures(cur, ticker, [
            {'rcept_no': r, 'report_nm': nm, 'rcept_dt': d} for r, nm, d in rows])


def _dates(conn, t, y, rt):
    with conn.cursor() as cur:
        return resolve_dates(cur, t, y, rt)


@pytest.fixture()
def use_test_conn(conn, monkeypatch):
    @contextmanager
    def _db():
        yield conn
    monkeypatch.setattr(pit_loader, 'db_conn', _db)
    monkeypatch.setattr(dq_gate, 'db_conn', _db)
    return conn


# ── resolve_dates ──────────────────────────────────────────────────────────────

def test_003240_late_amendment_protects_its_own_period(conn, make_stock):
    make_stock('C03240')
    _disc(conn, 'C03240', [
        ('A1', '사업보고서 (2017.12)', '20180402'),
        ('A2', '사업보고서 (2018.12)', '20190401'),
        ('A3', '[기재정정]사업보고서 (2017.12)', '20190417'),
    ])
    assert _dates(conn, 'C03240', 2017, 'FY') == (date(2018, 4, 2), date(2019, 4, 17), False)
    # 종전엔 A3 가 2018 키로 가 2018 FY 의 MIN·정정이 오염됐다
    assert _dates(conn, 'C03240', 2018, 'FY') == (date(2019, 4, 1), None, False)


def test_001210_prior_year_amendments_do_not_make_fy2015_early(conn, make_stock):
    make_stock('C01210')
    _disc(conn, 'C01210', [
        ('B1', '[기재정정]사업보고서 (2014.12)', '20150703'),
        ('B2', '[기재정정]사업보고서 (2013.12)', '20150703'),
        ('B3', '사업보고서 (2014.12)', '20150331'),
        ('B4', '사업보고서 (2015.12)', '20160330'),
    ])
    avail, amend, _ = _dates(conn, 'C01210', 2015, 'FY')
    assert avail == date(2016, 3, 30) and amend is None
    assert avail >= date(2015, 12, 31), '12월 결산 키 available_from ≥ 기간말'
    assert _dates(conn, 'C01210', 2014, 'FY') == (date(2015, 3, 31), date(2015, 7, 3), False)


def test_000150_multiple_late_amendments_use_last(conn, make_stock):
    make_stock('C00150')
    _disc(conn, 'C00150', [
        ('D1', '사업보고서 (2020.12)', '20210322'),
        ('D2', '[기재정정]사업보고서 (2020.12)', '20240418'),
        ('D3', '[기재정정]사업보고서 (2020.12)', '20241002'),
    ])
    assert _dates(conn, 'C00150', 2020, 'FY') == (date(2021, 3, 22), date(2024, 10, 2), False)
    assert _dates(conn, 'C00150', 2024, 'FY')[2] is True, '2024 키에는 공시가 없어야 한다'


@pytest.mark.parametrize('rt,orig,amend,y', [
    ('H1', ('반기보고서 (2022.06)', '20220816'), ('[기재정정]반기보고서 (2022.06)', '20230315'), 2022),
    ('Q1', ('분기보고서 (2022.03)', '20220516'), ('[첨부정정]분기보고서 (2022.03)', '20230110'), 2022),
    ('Q3', ('분기보고서 (2022.09)', '20221114'), ('[기재정정]분기보고서 (2022.09)', '20230320'), 2022),
])
def test_interim_amendment_contract(conn, make_stock, rt, orig, amend, y):
    """PIT-B: Q1·Q3 도 FY·H1 과 같은 계약 (종전 Q1·Q3 is_amendment 0건)."""
    make_stock('INT001')
    _disc(conn, 'INT001', [('O1', *orig), ('O2', *amend)])
    avail, amd, fb = _dates(conn, 'INT001', y, rt)
    assert (avail.strftime('%Y%m%d'), amd.strftime('%Y%m%d'), fb) == (orig[1], amend[1], False)


def test_attach_add_is_not_an_amendment(conn, make_stock):
    make_stock('ATT001')
    _disc(conn, 'ATT001', [('T1', '[첨부추가]사업보고서 (2016.12)', '20170331')])
    assert _dates(conn, 'ATT001', 2016, 'FY') == (date(2017, 3, 31), None, False)


def test_extension_filing_excluded(conn, make_stock):
    make_stock('EXT001')
    _disc(conn, 'EXT001', [
        ('E1', '사업보고서제출기한연장신고서 (2023.12)', '20240329'),
        ('E2', '[기재정정]사업보고서제출기한연장신고서 (2023.12)', '20240401'),
        ('E3', '사업보고서 (2023.12)', '20240412'),
    ])
    assert _dates(conn, 'EXT001', 2023, 'FY') == (date(2024, 4, 12), None, False)
    with conn.cursor() as cur:
        assert source_rcept_no(cur, 'EXT001', 2023, 'FY') == 'E3'


def test_source_rcept_no_prefers_first_non_amendment(conn, make_stock):
    make_stock('SRC001')
    _disc(conn, 'SRC001', [
        ('Z9', '사업보고서 (2021.12)', '20220330'),
        ('A0', '[기재정정]사업보고서 (2021.12)', '20220601'),   # rcept_no 는 앞서지만 정정
    ])
    with conn.cursor() as cur:
        assert source_rcept_no(cur, 'SRC001', 2021, 'FY') == 'Z9'


# ── 기존 행 재분류 ────────────────────────────────────────────────────────────

def test_reclassify_existing_rows_matches_new_ingest(conn, make_stock):
    """종전 규칙으로 들어간 행(연도 = 접수월 역산, is_amendment 미기록)을 재분류하면
    신규 적재와 같은 resolve_dates 가 나온다."""
    from scripts.pit_reclassify_disclosures import apply_changes, plan
    make_stock('RCL001')
    legacy = [  # (rcept_no, rcept_dt, report_nm, report_type, year(종전), is_amendment(종전))
        ('L1', date(2018, 4, 2), '사업보고서 (2017.12)', 'FY', 2017, False),
        ('L2', date(2019, 4, 17), '[기재정정]사업보고서 (2017.12)', 'FY', 2018, False),
        ('L3', date(2023, 3, 20), '[기재정정]분기보고서 (2022.09)', 'Q3', 2022, False),
        ('L4', date(2022, 11, 14), '분기보고서 (2022.09)', 'Q3', 2022, False),
        ('L5', date(2017, 3, 31), '[첨부추가]사업보고서 (2016.12)', 'FY', 2016, False),
    ]
    with conn.cursor() as cur:
        for rno, d, nm, rt, y, am in legacy:
            cur.execute("INSERT INTO disclosures (rcept_no, ticker, rcept_dt, report_nm, report_type, year, is_amendment)"
                        " VALUES (%s,'RCL001',%s,%s,%s,%s,%s)", (rno, d, nm, rt, y, am))
        cur.execute("SELECT rcept_no, ticker, rcept_dt, report_nm, report_type, year, is_amendment"
                    " FROM disclosures ORDER BY rcept_no")
        changes, periods = plan(cur.fetchall())
        assert {c['rcept_no'] for c in changes} == {'L2', 'L3'}
        with pytest.raises(ValueError, match='DRIFT-INGEST-001'):
            apply_changes(cur, changes, periods, rewrite_reason='cron')
        apply_changes(cur, changes, periods, rewrite_reason=R)
        cur.execute("SELECT count(*) FROM disclosure_periods")
        assert cur.fetchone()[0] == 5
    assert _dates(conn, 'RCL001', 2017, 'FY') == (date(2018, 4, 2), date(2019, 4, 17), False)
    assert _dates(conn, 'RCL001', 2022, 'Q3') == (date(2022, 11, 14), date(2023, 3, 20), False)
    assert _dates(conn, 'RCL001', 2018, 'FY')[2] is True
    # 멱등: 다시 계획하면 변경 0
    with conn.cursor() as cur:
        cur.execute("SELECT rcept_no, ticker, rcept_dt, report_nm, report_type, year, is_amendment"
                    " FROM disclosures ORDER BY rcept_no")
        assert plan(cur.fetchall())[0] == []


# ── PIT 재빌드 → 로더 → 게이트 ───────────────────────────────────────────────

def _fin(conn, t, y, rt, acct, amount, original=None, fs='CFS'):
    with conn.cursor() as cur:
        cur.execute("INSERT INTO financials (ticker, year, report_type, fs_div, account_nm, amount, original_amount)"
                    " VALUES (%s,%s,%s,%s,%s,%s,%s)", (t, y, rt, fs, acct, amount, original))


def test_rebuild_then_loader_switches_at_amendment(use_test_conn, make_stock):
    conn = use_test_conn
    make_stock('PIT001')
    _disc(conn, 'PIT001', [
        ('P1', '사업보고서 (2017.12)', '20180402'),
        ('P2', '[기재정정]사업보고서 (2017.12)', '20190417'),
    ])
    _fin(conn, 'PIT001', 2017, 'FY', '자본총계', 200.0, original=100.0)
    _fin(conn, 'PIT001', 2017, 'FY', '당기순이익', 50.0, original=None)   # 원본 미상
    with pytest.raises(ValueError):
        pit_loader.build_financials_pit(rewrite_reason='full')
    pit_loader.build_financials_pit(rewrite_reason=R)

    before = load_pit_series(conn, date(2018, 8, 1), n_years=1, report_type='FY')['PIT001'][0]
    assert before['자본총계'] == 100.0, '정정 전: 원본값'
    assert '당기순이익' not in before or before['당기순이익'] is None, '정정 전·원본 미상: 제외'
    after = load_pit_series(conn, date(2019, 4, 17), n_years=1, report_type='FY')['PIT001'][0]
    assert after['자본총계'] == 200.0 and after['당기순이익'] == 50.0, '정정일부터: 정정값'
    assert load_pit_series(conn, date(2018, 4, 1), n_years=1, report_type='FY').get('PIT001') is None
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT source_rcept_no, available_from, amendment_from FROM financials_pit")
        assert cur.fetchall() == [('P1', date(2018, 4, 2), date(2019, 4, 17))]


def test_gate_status_amended_boundary(use_test_conn, make_stock):
    """원본 자본잠식(REJECT) → 정정으로 정상(PASS). 정정일 전날 제외, 정정일부터 포함."""
    conn = use_test_conn
    make_stock('GTE001')
    _disc(conn, 'GTE001', [
        ('G1', '분기보고서 (2023.09)', '20231114'),
        ('G2', '[기재정정]분기보고서 (2023.09)', '20240305'),
    ])
    for acct, amt, orig in [('자본총계', 100.0, -10.0), ('자산총계', 300.0, 190.0),
                            ('부채총계', 200.0, 200.0), ('매출액', 50.0, 50.0), ('영업이익', 5.0, 5.0)]:
        _fin(conn, 'GTE001', 2023, 'Q3', acct, amt, original=orig)
    pit_loader.build_financials_pit(rewrite_reason=R)
    dq_gate.evaluate_ticker('GTE001', rewrite_reason=R)
    with conn.cursor() as cur:
        cur.execute("SELECT status, status_amended, amendment_from FROM universe_gate_pit")
        assert cur.fetchall() == [('REJECT', 'PASS', date(2024, 3, 5))]
    d = date(2024, 3, 5)
    assert load_gate_passed_tickers(conn, d - timedelta(days=1), report_type='Q3') == []
    assert load_gate_passed_tickers(conn, d, report_type='Q3') == ['GTE001']


def test_period_flags_mark_non_standard_keys_without_changing_status(use_test_conn, make_stock):
    """§3.6·부록 A: 비12월 결산 키는 플래그만 — status 는 그대로."""
    conn = use_test_conn
    make_stock('NDC001')
    with conn.cursor() as cur:
        cur.execute("UPDATE stocks SET fscl_month = 12 WHERE ticker = 'NDC001'")
    _disc(conn, 'NDC001', [
        ('N1', '사업보고서 (2016.06)', '20160928'),     # 결산월 변경 법인 (진단 042370 유형)
        ('N2', '사업보고서 (2017.12)', '20180330'),
    ])
    for y in (2016, 2017):
        for acct, amt in [('자본총계', 100.0), ('자산총계', 300.0), ('부채총계', 200.0),
                          ('매출액', 50.0), ('영업이익', 5.0)]:
            _fin(conn, 'NDC001', y, 'FY', acct, amt)
    dq_gate.evaluate_ticker('NDC001', rewrite_reason=R)
    with conn.cursor() as cur:
        cur.execute("SELECT year, status, flags FROM universe_gate_pit ORDER BY year")
        rows = cur.fetchall()
    assert [r[1] for r in rows] == ['PASS', 'PASS']
    assert 'P06:key_period_month:06' in rows[0][2] and 'P07:fscl_meta_mismatch' in rows[0][2]
    assert not any(f.startswith('P06') for f in rows[1][2]) and 'P07:fscl_meta_mismatch' in rows[1][2]
