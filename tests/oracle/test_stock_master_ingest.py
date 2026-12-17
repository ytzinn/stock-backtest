"""종목 마스터 증분 — 추가만 (2026-12-17). DB·네트워크 없음."""
from __future__ import annotations

import ast
import pathlib

from ingest import stock_master_ingest as SM

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _r(t, name, market='KOSDAQ'):
    return {'ticker': t, 'name': name, 'market': market}


def test_only_missing_tickers_are_planned_and_names_drive_exclusion():
    rows = [_r('000001', '기존전자'), _r('0011T0', '채비'), _r('0099X0', 'IBKS제25호스팩'), _r('3000R0', '이지스리츠')]
    out = SM.plan_new(rows, existing={'000001'})
    assert [o['ticker'] for o in out] == ['0011T0', '0099X0', '3000R0']
    assert [o['is_excluded'] for o in out] == [False, True, True]
    assert out[0]['exclude_reason'] is None and '스팩' in out[1]['exclude_reason']


def test_module_never_updates_or_deletes_existing_rows():
    """기존 행 수정·삭제 금지 — SQL 에 UPDATE·DELETE·TRUNCATE 가 없고 INSERT 는 전부 DO NOTHING."""
    src = (ROOT / 'ingest/stock_master_ingest.py').read_text(encoding='utf-8')
    sqls = [c.args[0].value for c in ast.walk(ast.parse(src))
            if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
            and c.func.attr in ('execute', 'executemany')
            and c.args and isinstance(c.args[0], ast.Constant) and isinstance(c.args[0].value, str)]
    assert sqls, 'SQL 을 찾지 못했다'
    for q in sqls:
        u = q.upper()
        assert 'DELETE ' not in u and 'TRUNCATE ' not in u and 'DO UPDATE' not in u
        assert not u.lstrip().startswith('UPDATE ')
        if 'INSERT' in u:
            assert 'ON CONFLICT' in u and 'DO NOTHING' in u


def test_exclusion_rule_is_defined_once():
    """rebuild_stocks_from_krx 가 같은 규칙을 import 한다 (재선언 금지)."""
    src = (ROOT / 'scripts/rebuild_stocks_from_krx.py').read_text(encoding='utf-8')
    assert 'from ingest.stock_master_ingest import EXCLUDE_NAME_PATTERNS' in src
    assert 'EXCLUDE_NAME_PATTERNS = [' not in src
