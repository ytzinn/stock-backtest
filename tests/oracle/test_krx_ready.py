"""수집 전 판정 (ingest.krx_ready, 2026-12-19 사용자 승인) — 네트워크·DB 없이."""
import json
from datetime import date

import pytest
import requests

from ingest import krx_ready as kr


def _status(tmp_path, **kw):
    p = tmp_path / 'data_freshness.json'
    p.write_text(json.dumps(kw), encoding='utf-8')
    return p


def test_collected_only_when_end_reached_without_errors(tmp_path):
    end = date(2026, 12, 18)
    assert kr.collected(end, _status(tmp_path, target_end='2026-12-18', errors=[]))
    assert kr.collected(end, _status(tmp_path, target_end='2026-12-21', errors=[]))
    assert not kr.collected(end, _status(tmp_path, target_end='2026-12-17', errors=[]))
    assert not kr.collected(end, _status(tmp_path, target_end='2026-12-18', errors=['price_ingest']))
    assert not kr.collected(end, _status(tmp_path, target_end='2026-12-18'))     # errors 키 없음
    assert not kr.collected(end, tmp_path / 'missing.json')
    bad = tmp_path / 'bad.json'
    bad.write_text('{', encoding='utf-8')
    assert not kr.collected(end, bad)


def test_classify():
    assert kr.classify({'KOSPI': 950, 'KOSDAQ': 1800}, {})[0] == kr.READY
    assert kr.classify({'KOSPI': 0, 'KOSDAQ': 0}, {})[0] == kr.NOT_READY
    assert kr.classify({'KOSPI': 950, 'KOSDAQ': 0}, {})[0] == kr.NOT_READY      # 한 시장만 게시
    assert kr.classify({'KOSPI': 950}, {'KOSDAQ': ('timeout', 'ReadTimeout')})[0] == kr.NOT_READY
    assert kr.classify({}, {'KOSPI': ('http5xx', 'HTTP 503'),
                            'KOSDAQ': ('connection', 'ConnectionError')})[0] == kr.NOT_READY
    assert kr.classify({'KOSPI': 950}, {'KOSDAQ': ('other', 'HTTPError 401')})[0] == kr.ERROR
    assert kr.classify({'KOSPI': 950}, {'KOSDAQ': ('format', 'OutBlock_1 없음')})[0] == kr.ERROR


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f'HTTP {self.status_code}')

    def json(self):
        return self._body


@pytest.mark.parametrize('behaviour, expected', [
    (lambda: _Resp(200, {'OutBlock_1': [{'ISU_CD': '005930'}]}), kr.READY),
    (lambda: _Resp(200, {'OutBlock_1': []}), kr.NOT_READY),
    (lambda: (_ for _ in ()).throw(requests.ReadTimeout('t')), kr.NOT_READY),
    (lambda: (_ for _ in ()).throw(requests.ConnectTimeout('t')), kr.NOT_READY),
    (lambda: _Resp(503, {}), kr.NOT_READY),
    (lambda: _Resp(401, {}), kr.ERROR),
    (lambda: _Resp(200, {'respMsg': 'x'}), kr.ERROR),
])
def test_probe(monkeypatch, behaviour, expected):
    monkeypatch.setattr(kr, '_get_api_key', lambda: 'k')
    monkeypatch.setattr(kr.requests, 'get', lambda *a, **k: behaviour())
    code, line = kr.probe(date(2026, 12, 18))
    assert code == expected, line
