"""delisting_ingest 날짜 결측 처리 — 2026-10 중순부터 잡을 죽인 'NaT' 삽입의 재발 방지.

네트워크·DB 를 타지 않는다. 커서는 질의 문자열로 응답을 고르는 가짜다.
"""
from __future__ import annotations

from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from ingest.delisting_ingest import _fill_listed_date, _to_date


@pytest.mark.parametrize('v', [None, pd.NaT, np.nan, float('nan'), '', '  '])
def test_missing_dates_become_none(v):
    assert _to_date(v) is None


@pytest.mark.parametrize('v,expected', [
    (pd.Timestamp('2026-10-14'), date(2026, 10, 14)),
    (datetime(2026, 10, 14, 0, 0), date(2026, 10, 14)),
    (date(2026, 10, 14), date(2026, 10, 14)),
    ('2026-10-14', date(2026, 10, 14)),
])
def test_present_dates_become_date(v, expected):
    out = _to_date(v)
    assert out == expected and type(out) is date


class _Cur:
    def __init__(self, stocks_ld, event_ld):
        self._ans = {'stocks': stocks_ld, 'events': event_ld}
        self._last = None
        self.queries = 0

    def execute(self, sql, params):
        self.queries += 1
        self._last = 'stocks' if 'FROM stocks' in sql else 'events'

    def fetchone(self):
        return (self._ans[self._last],)


def _item(listed):
    return {'ticker': '341170', 'listed_date': listed, 'delisted_date': date(2026, 10, 14)}


def test_source_value_is_kept_without_db_lookup():
    cur = _Cur(date(2000, 1, 1), date(2001, 1, 1))
    it = _item(date(2015, 3, 2))
    assert _fill_listed_date(cur, it) == 'source'
    assert it['listed_date'] == date(2015, 3, 2) and cur.queries == 0


def test_fill_prefers_stocks_then_listed_event_then_null():
    it = _item(None)
    assert _fill_listed_date(_Cur(date(2015, 3, 2), date(2016, 1, 1)), it) == 'stocks'
    assert it['listed_date'] == date(2015, 3, 2)

    it = _item(None)
    assert _fill_listed_date(_Cur(None, date(2016, 1, 1)), it) == 'listed_event'
    assert it['listed_date'] == date(2016, 1, 1)

    it = _item(None)
    assert _fill_listed_date(_Cur(None, None), it) == 'null'
    assert it['listed_date'] is None
