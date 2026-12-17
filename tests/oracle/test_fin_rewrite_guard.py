"""
재무 과거 행 재작성 가드 (설계서 PIT-A/B v1 §4 (가), 2026-12-17 사용자 승인).

`REWRITE_REASONS = {'pit_reclassify'}` 와 **실행 시점 검사**. test_ingest_rewrite_guard.py
(가격·시총)와 같은 계약: 기본값 없는 키워드 전용 인자, 목록 밖 사유는 DB·네트워크에
닿기 전에 ValueError. DB·네트워크 없음.
"""
from __future__ import annotations

import inspect

import pytest

from ingest import dq_gate, fin_rewrite, pit_loader, xbrl_historical_ingest as XH

GUARDED = [
    (pit_loader, 'build_financials_pit', ()),
    (dq_gate, 'evaluate_all', ()),
    (dq_gate, 'evaluate_ticker', ('005930',)),
    (XH, 'process_one', (None, '005930', 2020, 'FY')),
    (XH, 'update_original_amounts', (None, '005930', 2020, 'FY', [], {}, 1, 'R0')),
]


def test_reason_set_is_exactly_pit_reclassify():
    """새 사유 추가는 사용자 승인 필요 — 이 집합이 바뀌면 승인 기록과 함께 테스트도 바꾼다."""
    assert fin_rewrite.REWRITE_REASONS == {'pit_reclassify'}


@pytest.mark.parametrize('mod,name,_args', GUARDED, ids=lambda v: getattr(v, '__name__', v))
def test_rewrite_reason_keyword_only_no_default(mod, name, _args):
    par = inspect.signature(getattr(mod, name)).parameters['rewrite_reason']
    assert par.kind is inspect.Parameter.KEYWORD_ONLY, f'{name}: 키워드 전용이어야 한다'
    assert par.default is inspect.Parameter.empty, f'{name}: 기본값 {par.default!r}'


@pytest.mark.parametrize('mod,name,args', GUARDED, ids=lambda v: getattr(v, '__name__', v))
@pytest.mark.parametrize('reason', ['cron', 'incremental', '', 'full'])
def test_rejects_unlisted_reason_before_side_effects(mod, name, args, reason, monkeypatch):
    def _boom(*a, **k):
        raise AssertionError('가드보다 DB 접속이 먼저 일어났다')
    monkeypatch.setattr(mod, 'db_conn', _boom, raising=False)
    with pytest.raises(ValueError, match='DRIFT-INGEST-001'):
        getattr(mod, name)(*args, rewrite_reason=reason)


def test_reclassify_script_requires_reason_for_apply():
    import importlib
    S = importlib.import_module('scripts.pit_reclassify_disclosures')
    src = inspect.getsource(S.main)
    assert "check_rewrite('pit_reclassify_disclosures'" in src
    assert 'confirm_db' in src
