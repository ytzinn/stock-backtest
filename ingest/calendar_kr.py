"""XKRX 거래일 달력 (exchange_calendars). 휴장 판정을 KRX 응답 0행으로 대신하지 않는다 —
아직 게시 전인 날을 휴장으로 오인하면 그날이 영구히 빠진다."""
from __future__ import annotations

from datetime import date, timedelta


def _cal():
    import exchange_calendars as xc   # 의존성 누락은 ImportError 로 즉시 드러난다
    return xc.get_calendar('XKRX')


def sessions(start: date, end: date) -> list[date]:
    """start~end(양끝 포함) XKRX 거래일, 오름차순."""
    if end < start:
        return []
    s = _cal().sessions_in_range(start.isoformat(), end.isoformat())
    return [x.date() for x in s]


def previous_session(today: date) -> date:
    """today 보다 엄격히 이전인 마지막 거래일 (수집 end 기본값)."""
    s = sessions(today - timedelta(days=20), today - timedelta(days=1))
    if not s:
        raise RuntimeError(f'{today} 이전 20일에 XKRX 거래일이 없다 — 달력 확인')
    return s[-1]
