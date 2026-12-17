"""KRX 공식 가격 경로 — 수정계수·보류·재작성 가드 (2026-12-17 가격 원천 전환).

재발 방지 대상: 2026-09-15~11-05 증분 수집이 겹침 구간의 **네이버 종가를 저장값과 대조**해
어긋나면 전체 이력을 재수집했고, 9/14 이후 네이버 종가가 바뀌자 매일 1,600~1,900종목이
전체 재작성됐다. 원인은 서로 다른 원천끼리의 대조다.
네트워크·DB 를 타지 않는다.
"""
from __future__ import annotations

import ast
import inspect
import pathlib
from datetime import date
from decimal import Decimal as D

import pytest

from ingest import krx_ohlcv as K
from ingest import price_ingest as PI

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _row(t, d, close, cmp_prev=0, volume=1000, o=None, h=None, l=None):
    close, cmp_prev = D(close), D(cmp_prev)
    return {'ticker': t, 'date': d, 'market': 'KOSPI',
            'open': D(o) if o else close, 'high': D(h) if h else close, 'low': D(l) if l else close,
            'close': close, 'cmp_prev': cmp_prev, 'base_price': close - cmp_prev,
            'volume': volume, 'value': None, 'shares': None, 'market_cap': None}


D1, D2, D3 = date(2026, 9, 11), date(2026, 9, 14), date(2026, 9, 15)


# ── 재발 방지 ────────────────────────────────────────────────────────────────

def test_daily_plan_never_reads_another_source():
    """판정 함수는 price_history 값(다른 원천)을 입력으로 받지 않는다.

    저장된 price_history 종가가 KRX 와 전부 달라도(9/14 이후 네이버 값), KRX 원본끼리
    기준가 비율이 1 이면 재작성(rescale)은 0건이어야 한다.
    """
    params = list(inspect.signature(PI.plan_day).parameters)
    assert params == ['today', 'prev', 'have_history', 'holds']
    prev = {t: _row(t, D2, 10000) for t in ('A', 'B', 'C')}
    today = {t: _row(t, D3, 10100, cmp_prev=100) for t in ('A', 'B', 'C')}
    plan = PI.plan_day(today, prev, have_history={'A', 'B', 'C'}, holds=set())
    assert plan['rescale'] == {} and plan['hold'] == {}
    assert plan['insert'] == ['A', 'B', 'C']


def test_cross_source_overlap_refetch_is_gone():
    """네이버 대 저장값 대조 → 전체 재수집 경로가 코드에서 사라졌고, 기본 경로는 KRX 다."""
    assert not hasattr(PI, 'collect_incremental')
    assert not hasattr(PI, '_stored_closes')
    tree = ast.parse((ROOT / 'ingest/price_ingest.py').read_text(encoding='utf-8'))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'ingest_incremental_krx')
    names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)} | \
            {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)}
    assert '_fetch_df' not in names and 'collect_price_and_turnover' not in names


# ── 수정계수 ────────────────────────────────────────────────────────────────

def test_split_rescales_history_and_inserts():
    prev = {'A': _row('A', D2, 10000)}
    today = {'A': _row('A', D3, 5100, cmp_prev=100)}        # 기준가 5000 / 전일 10000 = 0.5
    plan = PI.plan_day(today, prev, have_history={'A'}, holds=set())
    assert plan['rescale'] == {'A': D('0.5')} and plan['insert'] == ['A']


@pytest.mark.parametrize('prev_vol,base,reason', [
    (1000, 20000, 'factor_up'),          # 병합·감자: 기준가 상향
    (0,    5000,  'after_suspension'),   # 정지 뒤 기준가 재평가
    (1000, 400,   'extreme'),
])
def test_anomalies_are_held_not_applied(prev_vol, base, reason):
    prev = {'A': _row('A', D2, 10000, volume=prev_vol)}
    today = {'A': _row('A', D3, base, cmp_prev=0)}
    plan = PI.plan_day(today, prev, have_history={'A'}, holds=set())
    assert plan['hold']['A'][0] == reason
    assert 'A' not in plan['insert'] and plan['rescale'] == {}


@pytest.mark.parametrize('prev_close,base,expect', [
    (2007, 2010, 1),            # 스팩: 호가 단위(5원) 미만 차 → 반올림, 이벤트 아님
    (2357, 2360, 1),
    (10000, 10000, 1),
    (2000, 1990, D('0.995')),   # 호가 단위(5원) 이상 → 이벤트
    (1_000_000, 999_500, 1),    # 50만원 이상 단위 1,000원
])
def test_tick_rounding_is_not_an_event(prev_close, base, expect):
    assert K.event_factor(prev_close, base) == expect


def test_spac_rounding_does_not_hold_or_rescale():
    prev = {'S': _row('S', D2, 2007)}
    today = {'S': _row('S', D3, 2000, cmp_prev=-10)}        # 기준가 2010
    plan = PI.plan_day(today, prev, have_history={'S'}, holds=set())
    assert plan['hold'] == {} and plan['rescale'] == {} and plan['insert'] == ['S']


def test_gap_and_new_listing_and_active_hold():
    today = {'G': _row('G', D3, 100), 'N': _row('N', D3, 100), 'H': _row('H', D3, 100)}
    prev = {'H': _row('H', D2, 100)}
    plan = PI.plan_day(today, prev, have_history={'G', 'H'}, holds={'H'})
    assert plan['hold'] == {'G': ('gap', '직전 거래일 KRX 행 없음')}
    assert plan['insert'] == ['N'] and plan['skipped_hold'] == ['H']


def test_adjust_series_matches_split_semantics():
    s = [_row('A', D1, 10000, volume=100), _row('A', D2, 10000, volume=100),
         _row('A', D3, 5000, cmp_prev=0, volume=300)]
    ev = K.detect_events(s, [D1, D2, D3])
    assert [(e.date, e.factor, e.kind) for e in ev] == [(D3, D('0.5'), 'normal')]
    adj = K.adjust_series(s, ev)
    assert [r['close'] for r in adj] == [5000.0, 5000.0, 5000.0]
    assert [r['volume'] for r in adj] == [200, 200, 300]
    assert adj[0]['turnover'] == 200 * 5000.0          # 거래대금 불변


def test_suspended_row_follows_existing_convention():
    r = _row('A', D2, 1040, volume=0)
    r['open'] = r['high'] = r['low'] = None
    out = K.adjust_series([r], [])[0]
    assert out['open'] == out['high'] == out['low'] == out['close'] == 1040.0
    assert out['volume'] is None and out['turnover'] is None and out['is_suspended'] is True


def test_gap_in_sessions_is_anomaly():
    s = [_row('A', D1, 100), _row('A', D3, 100)]            # D2 누락
    ev = K.detect_events(s, [D1, D2, D3])
    assert ev[0].reason == 'gap'
    with pytest.raises(ValueError):
        K.adjust_series(s, ev)


# ── 재작성 가드 ──────────────────────────────────────────────────────────────

class _NoCur:
    def executemany(self, *a):  # pragma: no cover — 호출되면 가드가 뚫린 것
        raise AssertionError('가드보다 먼저 쓰기가 일어났다')

    execute = executemany


def test_krx_official_rejects_rows_before_switch_date():
    rows = [{'ticker': 'A', 'date': date(2026, 9, 11)}]
    with pytest.raises(ValueError, match='krx_official'):
        PI.write_rows(_NoCur(), rows, rewrite_reason='krx_official')


@pytest.mark.parametrize('fn', ['write_rows', 'rescale_history'])
def test_new_writers_require_explicit_reason(fn):
    par = inspect.signature(getattr(PI, fn)).parameters['rewrite_reason']
    assert par.kind is inspect.Parameter.KEYWORD_ONLY and par.default is inspect.Parameter.empty


def test_unknown_reason_rejected_before_any_write():
    with pytest.raises(ValueError, match='DRIFT-INGEST-001'):
        PI.rescale_history(_NoCur(), 'A', D3, 0.5, rewrite_reason='because')


def test_missed_days_are_backfilled_on_next_run():
    """수집이 실패한 날(잠금 대기 초과 등)은 다음 실행이 빠짐없이 따라잡는다 — 휴장일은 건너뛴다."""
    pytest.importorskip('exchange_calendars')
    # 12/16 까지 받은 뒤 12/17·12/18 이틀 실패 → 12/22 실행은 12/17·18·21 을 모두 받는다
    assert PI.days_to_collect(date(2026, 12, 16), date(2026, 12, 21)) == [
        date(2026, 12, 17), date(2026, 12, 18), date(2026, 12, 21)]
    # 성탄절(12/25)·연말 휴장(12/31) 건너뜀
    got = PI.days_to_collect(date(2026, 12, 23), date(2027, 1, 4))
    assert date(2026, 12, 25) not in got and date(2026, 12, 31) not in got
    assert got[0] == date(2026, 12, 24) and got[-1] == date(2027, 1, 4)
    assert PI.days_to_collect(date(2026, 12, 16), date(2026, 12, 16)) == []


def test_extra_holiday_not_a_session():
    """제헌절(2026년부터 매년 07-17)은 거래일 목록에서 빠진다 — 2026 이전은 그대로 거래일."""
    pytest.importorskip('exchange_calendars')
    from ingest.calendar_kr import is_extra_holiday, sessions
    assert sessions(date(2026, 7, 16), date(2026, 7, 20)) == [date(2026, 7, 16), date(2026, 7, 20)]
    assert is_extra_holiday(date(2028, 7, 17))      # 월요일 (달력 기본 범위가 1년 앞까지라 sessions 로는 확인 불가)
    assert date(2025, 7, 17) in sessions(date(2025, 7, 16), date(2025, 7, 18))          # 재지정 전
    assert is_extra_holiday(date(2031, 7, 17)) and not is_extra_holiday(date(2025, 7, 17))
