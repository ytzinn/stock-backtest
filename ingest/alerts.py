"""
일별 수집 알림 — 문구와 전송을 한곳에 (2026-12-19 사용자 승인).

모든 알림(성공 요약·실패)은 send() 하나로 나간다. ops/daily_ingest.sh 는 문구를 직접 만들지 않고
`python -m ingest.alerts fail --kind ...` / `summary` 를 부른다 — 실패 문구 형식은 tests/oracle/test_alerts.py 가 고정한다.

전송: portfolio 의 텔레그램 봇(~/portfolio/src/report/notify.py send) 을 portfolio venv 로 별도 프로세스 실행.
  portfolio 저장소는 수정하지 않는다. 그쪽 send() 는 모듈 상수 PREFIX("[portfolio] ")를 앞에 붙이므로,
  이 호출 프로세스 안에서만 PREFIX 를 비우고 우리 머리말 "[backtest] " 하나만 붙인다.

    python -m ingest.alerts fail --kind not_ready --end 20261218 --until 12:00 --attempts 6 --detail "..."
    python -m ingest.alerts summary < messages.txt     # data_freshness after 출력(줄 단위)
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

PREFIX = '[backtest] '
MAX_LEN = 900
PORTFOLIO = Path(os.environ.get('BACKTEST_NOTIFY_PORTFOLIO', Path.home() / 'portfolio'))

_SENDER = r"""
import sys
sys.path.insert(0, 'src')
import report.notify as n
n.PREFIX = ''          # 이 프로세스 안에서만 — 머리말은 호출자(stock-backtest)가 붙인다
raise SystemExit(0 if n.send(sys.argv[1]) else 1)
"""

FAIL_KINDS = ('calendar', 'probe_error', 'not_ready', 'lock_timeout', 'status_failed')


def fail_message(kind: str, *, end: str = '', until: str = '', attempts: int = 0,
                 detail: str = '', lock: str = '', errors: str = '') -> str:
    """실패 알림 본문 (머리말 제외). kind 별 형식은 테스트로 고정."""
    if kind == 'calendar':
        return '수집 실패: 거래일 달력 계산 오류'
    if kind == 'probe_error':
        return f'수집 실패: KRX {end} 조회 오류 (시도 {attempts}회) — {detail}'
    if kind == 'not_ready':
        return f'수집 실패: KRX {end} 자료가 {until} KST 까지 미게시 (시도 {attempts}회, 마지막: {detail})'
    if kind == 'lock_timeout':
        return f'수집 실패: 잠금({lock}) 3시간 대기 초과 — 연구 실행이 잡고 있을 수 있음'
    if kind == 'status_failed':
        return f'수집 상태 기록 실패 (data_freshness after). 단계 오류: {errors or "없음"}'
    raise ValueError(f'알 수 없는 kind: {kind}')


def compose(body: str) -> str:
    """머리말 하나 + 본문, 길이 제한."""
    return (PREFIX + body.strip())[:MAX_LEN]


def send(body: str, *, run=subprocess.run) -> bool:
    """알림 1건 전송. 실패해도 예외를 내지 않고 False (알림 실패가 수집 결과를 바꾸지 않게)."""
    text = compose(body)
    try:
        r = run([str(PORTFOLIO / '.venv' / 'bin' / 'python'), '-c', _SENDER, text],
                cwd=str(PORTFOLIO), timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        print(f'알림 전송 실패 ({type(e).__name__}): {text[:120]}', file=sys.stderr)
        return False
    if r.returncode != 0:
        print(f'알림 전송 실패 (rc={r.returncode}): {text[:120]}', file=sys.stderr)
        return False
    return True


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    f = sub.add_parser('fail')
    f.add_argument('--kind', required=True, choices=FAIL_KINDS)
    for k in ('end', 'until', 'detail', 'lock', 'errors'):
        f.add_argument(f'--{k}', default='')
    f.add_argument('--attempts', type=int, default=0)
    sub.add_parser('summary')
    a = ap.parse_args()
    if a.cmd == 'fail':
        body = fail_message(a.kind, end=a.end, until=a.until, attempts=a.attempts,
                            detail=a.detail, lock=a.lock, errors=a.errors)
    else:
        body = sys.stdin.read()
        if not body.strip():
            return
    print(compose(body))
    sys.exit(0 if send(body) else 1)


if __name__ == '__main__':
    main()
