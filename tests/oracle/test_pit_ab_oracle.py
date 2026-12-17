"""
PIT-A·PIT-B 수정 오라클 (설계서 `docs/설계/DESIGN_PIT_AB_fix_v1.md` §5.1 · 부록 B.3-2).

DB·네트워크 없음. **깨지면 수정이 틀린 것이다.**

1. 보고서명 분류 표: 정정 접두 3종(+없음) × 보고서 4종 × 기간 연도 ≠ 접수 연도
2. 진단 사례 001210 FY2015 · 003240 FY2017 · 000150 FY2020 (DIAG_PIT_FYH1_report §2)
3. 성질: 12월 결산 키의 available_from(= 키에 모인 공시의 최소 접수일) ≥ 기간말
4. is_amendment·disclosure_periods 기록 (upsert 캡처)
5. XBRL 해석기: 13개 실제 공시의 XBRL 이 `fnlttSinglAcntAll` 원 행과 같은 값
   (2026-12-17 수집 픽스처 tests/oracle/fixtures/xbrl_cases/, [첨부추가] 불일치 6건 포함)
"""
from __future__ import annotations

import gzip
import inspect
import json
import random
from datetime import date, timedelta
from pathlib import Path

import pytest

from ingest.dart_ingest import (
    AMENDMENT_PREFIXES,
    _classify_disclosure,
    _upsert_disclosures,
    disclosure_key_year,
)
from ingest.xbrl_mapper import (
    parse_xbrl_instance,
    parse_xbrl_zip,
    reconcile_rounding,
    rounding_tolerance,
)

FIXTURES = Path(__file__).parent / 'fixtures' / 'xbrl_cases'


def _key(nm: str, d: date):
    c = _classify_disclosure(nm, d)
    return c.report_type, disclosure_key_year(c, d), c.is_amendment


# ── 1. 분류 표 ─────────────────────────────────────────────────────────────────
# 독립 진실값: 보고서명 기간 (YYYY.MM) 의 연도가 기간 키다 (12월 결산 = DART bsns_year).
# 정정 접두 [기재정정]·[첨부정정] 만 정정, [첨부추가] 는 정정 아님 (부록 A.2 사용자 확정).

BASES = [  # (보고서명 본체, 기대 report_type, 기간 연도)
    ('사업보고서 (2020.12)', 'FY', 2020),
    ('반기보고서 (2020.06)', 'H1', 2020),
    ('분기보고서 (2020.03)', 'Q1', 2020),
    ('분기보고서 (2020.09)', 'Q3', 2020),
]
PREFIXES = [('', False), ('[기재정정]', True), ('[첨부정정]', True), ('[첨부추가]', False)]
# 접수일: 정상 제출 · 다음 해 · 4년 뒤 (기간 연도 ≠ 접수 연도)
RCEPT = [date(2021, 3, 30), date(2021, 8, 14), date(2024, 4, 18), date(2024, 10, 2)]


@pytest.mark.parametrize('body,rt,py', BASES)
@pytest.mark.parametrize('prefix,is_am', PREFIXES)
@pytest.mark.parametrize('rcept', RCEPT)
def test_classification_table(body, rt, py, prefix, is_am, rcept):
    assert _key(prefix + body, rcept) == (rt, py, is_am)


def test_amendment_prefix_set_is_exactly_two():
    assert AMENDMENT_PREFIXES == {'기재정정', '첨부정정'}


def test_extension_filing_flagged_and_not_amendment():
    c = _classify_disclosure('사업보고서제출기한연장신고서 (2023.12)', date(2024, 3, 29))
    assert c.report_type == 'FY' and c.is_extension and not c.is_amendment
    c = _classify_disclosure('[기재정정]사업보고서제출기한연장신고서 (2021.12)', date(2022, 3, 30))
    assert c.is_extension     # 정정 접두가 있어도 연장신고서 — resolve_dates 가 뺀다


def test_unparsed_period_falls_back_to_rcept_rule():
    """보고서명에 기간이 없을 때만 종전 역산 (FY: 1~6월 접수 → 전년)."""
    assert _key('사업보고서', date(2021, 3, 30)) == ('FY', 2020, False)
    assert _key('사업보고서', date(2021, 9, 1)) == ('FY', 2021, False)


def test_non_december_period_year_is_period_end_year():
    """[검증된 사실 2026-12-17] DART bsns_year = 기간말 달력 연도 (비12월 결산 표본 6건)."""
    assert _key('사업보고서 (2026.03)', date(2026, 6, 11))[:2] == ('FY', 2026)
    assert _key('반기보고서 (2025.09)', date(2025, 11, 7))[:2] == ('H1', 2025)
    assert _key('반기보고서 (2025.12)', date(2026, 2, 19))[:2] == ('H1', 2025)


# ── 2. 진단 사례 ───────────────────────────────────────────────────────────────

def test_case_001210_fy2015_prior_year_amendments_leave_the_key():
    """2015-07-03 `[기재정정]사업보고서 (2014.12)`·`(2013.12)` 가 종전엔 2015 키로 들어가
    FY2015 available_from = 2015-07-03 (기간말 이전!) 이 됐다."""
    assert _key('[기재정정]사업보고서 (2014.12)', date(2015, 7, 3)) == ('FY', 2014, True)
    assert _key('[기재정정]사업보고서 (2013.12)', date(2015, 7, 3)) == ('FY', 2013, True)
    assert _key('사업보고서 (2015.12)', date(2016, 3, 30)) == ('FY', 2015, False)


def test_case_003240_fy2017_amendment_routes_to_its_period():
    """2019-04-17 `[기재정정]사업보고서 (2017.12)` — 종전 2018 키, 이제 2017 키의 정정."""
    assert _key('사업보고서 (2017.12)', date(2018, 4, 2)) == ('FY', 2017, False)
    assert _key('[기재정정]사업보고서 (2017.12)', date(2019, 4, 17)) == ('FY', 2017, True)


def test_case_000150_fy2020_late_amendments_route_to_2020():
    """2024-04-18·2024-10-02 `[기재정정]사업보고서 (2020.12)` — 종전 2024 키."""
    for d in (date(2024, 4, 18), date(2024, 10, 2)):
        assert _key('[기재정정]사업보고서 (2020.12)', d) == ('FY', 2020, True)


# ── 3. 성질: 12월 결산 키의 available_from ≥ 기간말 ───────────────────────────

PERIOD_END = {'FY': (12, 31), 'H1': (6, 30), 'Q1': (3, 31), 'Q3': (9, 30)}
BODY = {'FY': '사업보고서 ({y}.12)', 'H1': '반기보고서 ({y}.06)',
        'Q1': '분기보고서 ({y}.03)', 'Q3': '분기보고서 ({y}.09)'}


def test_property_available_from_not_before_period_end():
    """임의의 공시 묶음(정정·지연 포함, 접수일은 항상 기간말 이후 — 현실 제약)을 분류해
    키별 MIN(접수일) 을 내면, 그 키 기간말 이전인 키가 없어야 한다.
    종전 접수월 역산은 이 성질을 어겼다 (001210 FY2015 = 2015-07-03)."""
    rng = random.Random(20261217)
    keys: dict[tuple, date] = {}
    for _ in range(4000):
        rt = rng.choice(list(BODY))
        y = rng.randint(2014, 2025)
        m, d = PERIOD_END[rt]
        lag = rng.choice([rng.randint(1, 90), rng.randint(91, 400), rng.randint(400, 3000)])
        rc = date(y, m, d) + timedelta(days=lag)
        nm = rng.choice(['', '[기재정정]', '[첨부정정]', '[첨부추가]']) + BODY[rt].format(y=y)
        k_rt, k_y, _ = _key(nm, rc)
        k = (k_rt, k_y)
        keys[k] = min(keys.get(k, rc), rc)
    for (rt, y), first in keys.items():
        m, d = PERIOD_END[rt]
        assert first >= date(y, m, d), (rt, y, first)


# ── 4. upsert 가 is_amendment·기간을 기록하는가 ─────────────────────────────────

class _Cap:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))


def test_upsert_records_is_amendment_and_period():
    cur = _Cap()
    _upsert_disclosures(cur, '003240', [
        {'rcept_no': 'R1', 'report_nm': '사업보고서 (2017.12)', 'rcept_dt': '20180402'},
        {'rcept_no': 'R2', 'report_nm': '[기재정정]사업보고서 (2017.12)', 'rcept_dt': '20190417'},
        {'rcept_no': 'R3', 'report_nm': '[첨부추가]사업보고서 (2018.12)', 'rcept_dt': '20190401'},
        {'rcept_no': 'R4', 'report_nm': '[첨부정정]분기보고서 (2019.09)', 'rcept_dt': '20200301'},
    ])
    disc = [p for sql, p in cur.calls if 'INSERT INTO disclosures' in sql]
    per = [p for sql, p in cur.calls if 'INSERT INTO disclosure_periods' in sql]
    # (rcept_no, ticker, rcept_dt, report_nm, report_type, year, is_amendment)
    assert [(p[0], p[4], p[5], p[6]) for p in disc] == [
        ('R1', 'FY', 2017, False), ('R2', 'FY', 2017, True),
        ('R3', 'FY', 2018, False), ('R4', 'Q3', 2019, True),
    ]
    assert [p[:3] for p in per] == [('R1', 2017, 12), ('R2', 2017, 12), ('R3', 2018, 12), ('R4', 2019, 9)]
    sql = next(sql for sql, _ in cur.calls if 'INSERT INTO disclosures' in sql)
    assert 'is_amendment = EXCLUDED.is_amendment' in sql, 'ON CONFLICT 갱신 대상에 is_amendment'


# ── 5. XBRL 해석기 ─────────────────────────────────────────────────────────────

def _cases():
    return sorted(p.stem for p in FIXTURES.glob('*.json'))


def _load(name):
    meta = json.loads((FIXTURES / f'{name}.json').read_text(encoding='utf-8'))
    inst = gzip.decompress((FIXTURES / f'{name}.xbrl.gz').read_bytes())
    return meta, inst


def test_fixture_set_is_complete():
    """진단 3사례 + [첨부추가] 대조 10건(불일치 6 + 일치 4) = 13."""
    srcs = [_load(n)[0]['source'] for n in _cases()]
    assert sorted(srcs).count('diag') == 3
    assert srcs.count('attach6') == 6 and srcs.count('attach4') == 4


@pytest.mark.parametrize('name', _cases())
def test_parser_matches_fnlttSinglAcntAll(name):
    """같은 접수번호의 XBRL 당기값 = fnlttSinglAcntAll 저장값 (XBRL decimals 정밀도 안).

    expected 는 API 원 행을 dart_ingest._upsert_financials 로 저장했을 값. 비교 계정은
    양쪽에 다 있는 것 전부(계정별 20개 이상)."""
    meta, inst = _load(name)
    assert meta['same_filing'], 'API 가 준 rcept_no 와 XBRL 접수번호가 같아야 대조가 성립'
    ents = parse_xbrl_instance(inst, report_type=meta['report_type'])
    got = {e.account_nm: e for e in ents if e.fs_div == meta['fs_div'] and e.period_type == 'current'}
    exp = {k: v for k, v in meta['expected_fnlttSinglAcntAll'].items() if v is not None}
    common = sorted(set(got) & set(exp))
    assert len(common) >= 15, f'{name}: 대조 계정이 너무 적다 ({len(common)})'
    bad = [(a, exp[a], got[a].amount, got[a].xbrl_local) for a in common
           if abs(got[a].amount - exp[a]) > rounding_tolerance(got[a].decimals)]
    assert not bad, f'{name}: {bad}'


# 2026-12-17 DECISIONS 에 적은 6건의 불일치 계정 — 종전 해석기가 틀린 값을 집었던 자리.
SIX = [
    ('007340_H12026', '매출액', 2266973563000.0),          # 3개월·다른 축 문맥 혼동
    ('377740_Q32025', '당기순이익', 106499814644.0),      # decimals=-3 천원 반올림
    ('377740_Q32025', '매출액', 90351032769.0),
    ('035200_H12023', '배당금지급', 423225400.0),          # 자본변동표 DividendsPaid(−) 선택
    ('014680_Q12025', '매출액', 209572551800.0),          # 부문·지역 축 문맥
    ('014680_Q12025', '당기순이익', 35543082072.0),       # 자본변동표 구성요소 축
    ('128940_Q32022', '배당금지급', 21339425000.0),
    ('029480_H12026', '영업활동현금흐름', 149368573.0),   # 재작성(ReportedAmount) 축 문맥
]


@pytest.mark.parametrize('prefix,account,expected', SIX)
def test_six_documented_mismatches_are_fixed(prefix, account, expected):
    name = next(n for n in _cases() if n.startswith(prefix))
    meta, inst = _load(name)
    e = next(e for e in parse_xbrl_instance(inst, report_type=meta['report_type'])
             if e.account_nm == account and e.fs_div == meta['fs_div'] and e.period_type == 'current')
    stored, _ = reconcile_rounding(e.amount, e.decimals, expected)
    assert stored == expected


def test_parser_requires_report_type():
    """보고서 종류 없이는 누계 문맥을 고를 수 없다 — 기본값 금지."""
    for fn in (parse_xbrl_zip, parse_xbrl_instance):
        par = inspect.signature(fn).parameters['report_type']
        assert par.kind is inspect.Parameter.KEYWORD_ONLY and par.default is inspect.Parameter.empty
    with pytest.raises(ValueError):
        parse_xbrl_instance(b'<x/>', report_type='Q2')


def test_rounding_reconcile():
    # decimals=-3: ±500원 안이면 저장값(원 단위)
    assert reconcile_rounding(106_499_815_000, -3, 106_499_814_644) == (106_499_814_644.0, True)
    # 정밀도 밖이면 XBRL 값 그대로 (진짜 차이)
    assert reconcile_rounding(106_499_815_000, -3, 106_499_813_000) == (106_499_815_000, False)
    # 원 단위 XBRL 은 0.5 만 허용
    assert reconcile_rounding(1000.0, 0, 1001.0) == (1000.0, False)
    assert reconcile_rounding(1000.0, None, None) == (1000.0, False)
    assert rounding_tolerance(-6) == 500_000


def _mini_instance(facts):
    """합성 인스턴스: facts = [(local, ctx_id, value)], 문맥은 아래 고정 3개."""
    ctx = '''
<xbrli:context id="C_YTD"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier><xbrli:segment>
 <xbrldi:explicitMember dimension="ifrs-full:ConsolidatedAndSeparateFinancialStatementsAxis">ifrs-full:ConsolidatedMember</xbrldi:explicitMember>
</xbrli:segment></xbrli:entity><xbrli:period><xbrli:startDate>2023-01-01</xbrli:startDate><xbrli:endDate>2023-06-30</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:context id="C_3M"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier><xbrli:segment>
 <xbrldi:explicitMember dimension="ifrs-full:ConsolidatedAndSeparateFinancialStatementsAxis">ifrs-full:ConsolidatedMember</xbrldi:explicitMember>
</xbrli:segment></xbrli:entity><xbrli:period><xbrli:startDate>2023-04-01</xbrli:startDate><xbrli:endDate>2023-06-30</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:context id="C_RE"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier><xbrli:segment>
 <xbrldi:explicitMember dimension="ifrs-full:ConsolidatedAndSeparateFinancialStatementsAxis">ifrs-full:ConsolidatedMember</xbrldi:explicitMember>
 <xbrldi:explicitMember dimension="ifrs-full:ComponentsOfEquityAxis">ifrs-full:RetainedEarningsMember</xbrldi:explicitMember>
</xbrli:segment></xbrli:entity><xbrli:period><xbrli:startDate>2023-01-01</xbrli:startDate><xbrli:endDate>2023-06-30</xbrli:endDate></xbrli:period></xbrli:context>'''
    body = ''.join(f'<ifrs-full:{l} contextRef="{c}" unitRef="KRW" decimals="0">{v}</ifrs-full:{l}>' for l, c, v in facts)
    return (f'<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" '
            f'xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:ifrs-full="http://xbrl.ifrs.org/taxonomy/2021-03-24/ifrs-full">'
            f'{ctx}{body}</xbrli:xbrl>').encode()


def test_dividends_only_from_cash_flow_element():
    """자본변동표 DividendsPaid 만 있으면 배당금지급은 결측 (대체 금지). 현금흐름 요소가 있으면 그 값."""
    only_sce = _mini_instance([('DividendsPaid', 'C_YTD', '-500'), ('Revenue', 'C_YTD', '1000')])
    accts = {e.account_nm for e in parse_xbrl_instance(only_sce, report_type='H1')}
    assert '배당금지급' not in accts and '매출액' in accts
    both = _mini_instance([('DividendsPaid', 'C_YTD', '-500'),
                           ('DividendsPaidClassifiedAsFinancingActivities', 'C_YTD', '500')])
    e = [e for e in parse_xbrl_instance(both, report_type='H1') if e.account_nm == '배당금지급']
    assert [x.amount for x in e] == [500.0]


def test_cumulative_context_and_dimension_filter():
    """H1: 3개월 문맥·자본구성요소 축 문맥이 절댓값이 더 커도 누계 주 문맥을 고른다."""
    inst = _mini_instance([('Revenue', 'C_YTD', '1000'), ('Revenue', 'C_3M', '5000'),
                           ('ProfitLoss', 'C_YTD', '100'), ('ProfitLoss', 'C_RE', '9999')])
    got = {e.account_nm: e.amount for e in parse_xbrl_instance(inst, report_type='H1')
           if e.period_type == 'current'}
    assert got == {'매출액': 1000.0, '당기순이익': 100.0}
    # Q1 로 읽으면 6개월 누계는 기대 길이(3개월)가 아니므로 3개월 문맥이 당기
    got_q = {e.account_nm: e.amount for e in parse_xbrl_instance(inst, report_type='Q1')
             if e.period_type == 'current'}
    assert got_q == {'매출액': 5000.0}
