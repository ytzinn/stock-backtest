"""일별 수집 알림 문구·전송 경로 고정 (2026-12-19 사용자 승인) — 실제 전송 없음."""
import re
import subprocess
from datetime import date
from pathlib import Path

import pytest

from ingest import alerts as A
from ingest.data_freshness import run_messages

SH = Path(__file__).resolve().parents[2] / 'ops' / 'daily_ingest.sh'


@pytest.mark.parametrize('kind, kw, expected', [
    ('calendar', {}, '수집 실패: 거래일 달력 계산 오류'),
    ('probe_error', {'end': '20261218', 'attempts': 1, 'detail': 'error KOSPI=오류(HTTPError 401) KOSDAQ=1838'},
     '수집 실패: KRX 20261218 조회 오류 (시도 1회) — error KOSPI=오류(HTTPError 401) KOSDAQ=1838'),
    ('not_ready', {'end': '20261218', 'until': '12:00', 'attempts': 6, 'detail': 'not_ready KOSPI=0 KOSDAQ=0'},
     '수집 실패: KRX 20261218 자료가 12:00 KST 까지 미게시 (시도 6회, 마지막: not_ready KOSPI=0 KOSDAQ=0)'),
    ('lock_timeout', {'lock': '/tmp/backtest_ingest.lock'},
     '수집 실패: 잠금(/tmp/backtest_ingest.lock) 3시간 대기 초과 — 연구 실행이 잡고 있을 수 있음'),
    ('status_failed', {'errors': 'price_ingest freshness-after'},
     '수집 상태 기록 실패 (data_freshness after). 단계 오류: price_ingest freshness-after'),
])
def test_fail_message_format(kind, kw, expected):
    assert A.fail_message(kind, **kw) == expected


def test_all_kinds_covered_and_unknown_rejected():
    for k in A.FAIL_KINDS:
        assert A.fail_message(k)
    with pytest.raises(ValueError):
        A.fail_message('nope')


def test_single_prefix_and_length():
    assert A.compose('수집 실패: x') == '[backtest] 수집 실패: x'
    assert not A.compose('a').startswith('[backtest] [backtest]')
    assert len(A.compose('가' * 5000)) == A.MAX_LEN


def test_send_blanks_portfolio_prefix_and_passes_one_prefix():
    calls = []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw))
        return subprocess.CompletedProcess(cmd, 0)

    assert A.send('수집 실패: x', run=fake_run)
    cmd, kw = calls[0]
    assert Path(cmd[0]).parts[-3:] == ('.venv', 'bin', 'python') and cmd[1] == '-c'
    assert "n.PREFIX = ''" in cmd[2] and 'n.send(sys.argv[1])' in cmd[2]
    assert cmd[3] == '[backtest] 수집 실패: x'
    assert kw['cwd'] == str(A.PORTFOLIO)


def test_send_failure_is_false_not_exception():
    assert not A.send('x', run=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1))

    def boom(cmd, **kw):
        raise FileNotFoundError('no venv')
    assert not A.send('x', run=boom)


def test_shell_sends_only_through_ingest_alerts():
    """실패·요약 알림이 같은 전송 함수(ingest.alerts.send)를 쓰는지: 셸에 직접 전송·문구가 없어야 한다."""
    sh = SH.read_text(encoding='utf-8')
    code = '\n'.join(l for l in sh.splitlines() if not l.lstrip().startswith('#'))
    assert 'report.notify' not in code and 'portfolio' not in code
    assert '수집 실패' not in code                      # 실패 문구는 alerts.fail_message 에서만
    kinds = set(re.findall(r'\bfail (\w+)', code)) - {'kind'}
    assert kinds == set(A.FAIL_KINDS)                    # 모든 실패 지점이 fail() 경유, kind 누락·오타 없음
    assert '-m ingest.alerts summary' in code and '-m ingest.alerts fail' in code


def test_run_messages_name_tickers():
    msgs = run_messages([], 0, date(2026, 12, 18), date(2026, 12, 18),
                        ['014130', '024850'],
                        [('014130', '2026-12-17', '0.774380'), ('024850', '2026-12-17', '0.952601')],
                        [('021040', '2026-12-17', 'after_suspension'), ('021045', '2026-12-17', 'after_suspension')])
    assert msgs == [
        '수정주가 조정 2종목: 014130(2026-12-17 ×0.774380), 024850(2026-12-17 ×0.952601)',
        '가격 보류 신규 2종목: 021040(2026-12-17 after_suspension), 021045(2026-12-17 after_suspension)',
    ]
    assert run_messages([], 0, date(2026, 12, 18), date(2026, 12, 18), [], [], []) == []
    err = run_messages(['price_ingest'], 3, date(2026, 12, 15), date(2026, 12, 18), [], [], [])
    assert err[0] == '수집 실패: price_ingest' and err[1].startswith('가격 갱신 지연: 마지막 2026-12-15')
