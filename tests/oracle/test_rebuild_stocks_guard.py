"""rebuild_stocks_from_krx 파괴적 실행 가드 (2026-12-17). DB 에 닿기 전에 막히는지만 본다."""
from __future__ import annotations

import io
import sys

import pytest

from scripts import rebuild_stocks_from_krx as R


class _Tty(io.StringIO):
    def isatty(self):
        return True


@pytest.fixture
def no_db(monkeypatch):
    def boom(**_):
        raise AssertionError('가드를 지나 rebuild_stocks 가 호출됐다')
    monkeypatch.setattr(R, 'rebuild_stocks', boom)


def _run(monkeypatch, argv, stdin):
    monkeypatch.setattr(sys, 'argv', ['rebuild_stocks_from_krx', *argv])
    monkeypatch.setattr(sys, 'stdin', stdin)
    with pytest.raises(SystemExit) as e:
        R.main()
    return e.value.code


def test_no_flag_exits_before_db(monkeypatch, no_db):
    assert _run(monkeypatch, [], _Tty('WIPE FINANCIALS\n')) == 2


def test_flag_without_tty_exits(monkeypatch, no_db):
    assert _run(monkeypatch, ['--i-understand-this-wipes-financials'], io.StringIO('WIPE FINANCIALS\n')) == 2


def test_flag_with_wrong_phrase_exits(monkeypatch, no_db):
    assert _run(monkeypatch, ['--i-understand-this-wipes-financials'], _Tty('yes\n')) == 2


def test_flag_and_phrase_pass_guard():
    R.confirm_destructive(True, stdin=_Tty('WIPE FINANCIALS\n'), out=io.StringIO())


def test_dry_run_needs_no_flag(monkeypatch):
    called = {}
    monkeypatch.setattr(R, 'rebuild_stocks', lambda dry_run: called.setdefault('dry', dry_run))
    monkeypatch.setattr(sys, 'argv', ['x', '--dry-run'])
    R.main()
    assert called == {'dry': True}
