"""XKRX 거래일 달력 (exchange_calendars). 휴장 판정을 KRX 응답 0행으로 대신하지 않는다 —
아직 게시 전인 날을 휴장으로 오인하면 그날이 영구히 빠진다."""
from __future__ import annotations

from datetime import date, timedelta


#: exchange_calendars 가 모르는 **매년 반복** 휴장 규칙: (월, 일, 시작 연도, 근거)
#: 주말과 겹치는 해는 원래 거래일이 아니므로 영향 없음. 대체공휴일은 규칙으로 만들지 않는다(적용 여부 미확정)
#: — KRX 연간 휴장일 공지로 확인된 날만 EXTRA_HOLIDAYS 에 넣는다 (CLAUDE.md 데이터 지평/달력 절의 연 1회 절차).
ANNUAL_HOLIDAYS = (
    # 제헌절: 공휴일법 개정 (2026-01-29 국회 통과, 2026-02-03 국무회의 의결) → 2026년부터 매년 공휴일.
    # 2026-07-17 KRX Open API 0행·price_history 전 종목 부재로 실측 확인 (2026-12-17).
    # exchange_calendars 4.13.4(PyPI 최신, 2026-12-17 확인)는 "1949~2007년만" 으로 정의해 미반영.
    (7, 17, 2026, '제헌절 공휴일 재지정'),
)

#: KRX 연간 휴장일 공지로 확인된 개별 휴장 (대체공휴일 등). 날짜마다 공지 근거를 적는다.
EXTRA_HOLIDAYS: frozenset[date] = frozenset()


def is_extra_holiday(d: date) -> bool:
    if d in EXTRA_HOLIDAYS:
        return True
    return any(d.month == m and d.day == dd and d.year >= y0 for m, dd, y0, _ in ANNUAL_HOLIDAYS)


def _cal():
    import exchange_calendars as xc   # 의존성 누락은 ImportError 로 즉시 드러난다
    return xc.get_calendar('XKRX')


def sessions(start: date, end: date) -> list[date]:
    """start~end(양끝 포함) XKRX 거래일, 오름차순."""
    if end < start:
        return []
    s = _cal().sessions_in_range(start.isoformat(), end.isoformat())
    return [x.date() for x in s if not is_extra_holiday(x.date())]


def previous_session(today: date) -> date:
    """today 보다 엄격히 이전인 마지막 거래일 (수집 end 기본값)."""
    s = sessions(today - timedelta(days=20), today - timedelta(days=1))
    if not s:
        raise RuntimeError(f'{today} 이전 20일에 XKRX 거래일이 없다 — 달력 확인')
    return s[-1]
