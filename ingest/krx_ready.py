"""
일별 수집 전 판정 두 가지 (2026-12-19 사용자 승인 — 재시도 방식 수집).

    python -m ingest.krx_ready done  --end 20261218   # 0: 이미 수집됨(조용히 종료), 1: 수집 필요
    python -m ingest.krx_ready probe --end 20261218   # 0: KRX 게시됨, 3: 미게시(0행·timeout), 1: 그 밖의 오류

done  — status/data_freshness.json 의 마지막 수집이 target_end >= end 이고 errors 가 비었을 때만 '수집됨'.
        오류가 남은 실행은 수집됨으로 보지 않는다 (다시 돌려도 증분·멱등).
probe — end 하루치를 KOSPI·KOSDAQ 각 1회 조회. 두 시장 모두 행이 있어야 게시로 본다.
        재시도는 호출자(ops/daily_ingest.sh)가 30분 간격으로 한다 — 여기서는 1회만.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

import requests

from ingest.krx_daily_ingest import KRX_BASE, _get_api_key
from ingest.krx_ohlcv import MARKETS

STATUS = Path(__file__).resolve().parents[1] / 'status' / 'data_freshness.json'
READY, NOT_READY, ERROR = 0, 3, 1


def _d(s: str) -> date:
    return datetime.strptime(s.replace('-', ''), '%Y%m%d').date()


def collected(end: date, status_path: Path = STATUS) -> bool:
    """end 거래일까지 오류 없이 수집된 기록이 있으면 True. 파일이 없거나 깨졌으면 False (수집 필요)."""
    try:
        st = json.loads(status_path.read_text(encoding='utf-8'))
        return _d(st['target_end']) >= end and st.get('errors') == []
    except (OSError, ValueError, KeyError, TypeError):
        return False


#: 재시도 대상 오류 (미게시·일시 장애로 본다). 그 밖의 오류(4xx·응답 형식)는 즉시 실패 — 기다려도 안 풀린다.
RETRYABLE = ('timeout', 'connection', 'http5xx')


def classify(counts: dict[str, int], errors: dict[str, tuple[str, str]]) -> tuple[int, str]:
    """시장별 행 수·오류(kind, 설명) → (종료코드, 한 줄 설명). 0행·RETRYABLE 오류는 미게시."""
    parts = [f'{m}={counts[m]}' if m in counts else f'{m}=오류({errors[m][1][:80]})'
             for _, m in MARKETS]
    line = ' '.join(parts)
    if any(kind not in RETRYABLE for kind, _ in errors.values()):
        return ERROR, 'error ' + line
    if errors or any(counts.get(m, 0) == 0 for _, m in MARKETS):
        return NOT_READY, 'not_ready ' + line
    return READY, 'ready ' + line


def probe(end: date, *, timeout: int = 30) -> tuple[int, str]:
    bas_dd = end.strftime('%Y%m%d')
    counts: dict[str, int] = {}
    errors: dict[str, tuple[str, str]] = {}
    for api_id, market in MARKETS:
        try:
            r = requests.get(f'{KRX_BASE}/{api_id}', headers={'AUTH_KEY': _get_api_key()},
                             params={'basDd': bas_dd}, timeout=timeout)
            if r.status_code >= 500:
                errors[market] = ('http5xx', f'HTTP {r.status_code}')
                continue
            r.raise_for_status()
            block = r.json().get('OutBlock_1')
            if block is None:
                errors[market] = ('format', 'OutBlock_1 없음')
            else:
                counts[market] = len(block)
        except requests.Timeout as e:
            errors[market] = ('timeout', type(e).__name__)
        except requests.ConnectionError as e:
            errors[market] = ('connection', type(e).__name__)
        except (requests.RequestException, ValueError) as e:
            errors[market] = ('other', f'{type(e).__name__}: {e}')
    return classify(counts, errors)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('check', choices=['done', 'probe'])
    ap.add_argument('--end', required=True, help='YYYYMMDD')
    a = ap.parse_args()
    end = _d(a.end)
    if a.check == 'done':
        sys.exit(0 if collected(end) else 1)
    code, line = probe(end)
    print(line)
    sys.exit(code)


if __name__ == '__main__':
    main()
