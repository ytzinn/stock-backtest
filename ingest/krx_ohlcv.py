"""
KRX Open API 일별 OHLCV(공식, 비수정) 적재와 수정계수 계산.

2026-12-17 사용자 승인 — 가격 원천 전환:
  2026-09-14 부터 pykrx(adjusted=True → 네이버 차트)·키움 ka10081 종가가 KRX 정규장
  공식 종가와 다르다(정규장 밖 거래가로 추정, 당일 KRX 고가·저가 범위를 벗어나는 날 있음).
  KRX Open API 종가는 다음 날 기준가와 100% 일치하는 공식 종가다.

수정주가 산출:
  기준가 base_t = close_t − cmp_prev_t,  계수 f_t = base_t / close_{t−1}
  f_t ≠ 1 이면 t 에 수정 이벤트(권리락·분할·병합 등). t 이전 가격 × f_t 가 수정주가다.
  2026-01-02~11-05 2,406종목 검증: 누적 계수 × KRX 종가 = 기존 수정주가, 2,404종목 0.5% 이내.

이상 계수는 자동 처리하지 않는다 (price_hold):
  factor_up        f > 1 — 감자·병합 등 기준가 상향
  after_suspension 직전 거래일 거래량 0(정지) 뒤 f ≠ 1 — 거래재개 기준가 재평가
  extreme          f < EXTREME_LOW
  gap              직전 거래일 KRX 행 부재 (재상장·일시 누락)

이 모듈의 계산 함수(factor·classify_event·adjust_series)는 DB·네트워크를 타지 않는다.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

import requests

from ingest.krx_daily_ingest import KRX_BASE, _get_api_key

log = logging.getLogger(__name__)

MARKETS = (('stk_bydd_trd', 'KOSPI'), ('ksq_bydd_trd', 'KOSDAQ'))
CALL_DELAY = 0.2
EXTREME_LOW = 0.05


class KrxFetchError(RuntimeError):
    """KRX API 호출·응답 해석 실패. 빈 결과로 대체하지 않는다."""


class KrxDataNotReady(RuntimeError):
    """거래일인데 KRX 가 0행을 준다 — 아직 미게시. 휴장으로 간주해 건너뛰면 안 된다."""


def _num(v) -> Decimal | None:
    s = str(v if v is not None else '').replace(',', '').strip()
    if s in ('', '-'):
        return None
    return Decimal(s)


def parse_item(it: dict, market: str) -> dict | None:
    """OutBlock_1 한 행 → 저장용 dict. 종목코드·종가가 없으면 None."""
    ticker = str(it.get('ISU_CD', '')).strip()
    close = _num(it.get('TDD_CLSPRC'))
    cmp_prev = _num(it.get('CMPPREVDD_PRC'))
    if len(ticker) != 6 or close is None or close <= 0 or cmp_prev is None:
        return None
    zero_none = lambda x: None if x is None or x == 0 else x  # noqa: E731
    vol = _num(it.get('ACC_TRDVOL'))
    return {
        'ticker': ticker, 'market': market, 'name': str(it.get('ISU_NM', '')).strip(),
        'open': zero_none(_num(it.get('TDD_OPNPRC'))),
        'high': zero_none(_num(it.get('TDD_HGPRC'))),
        'low': zero_none(_num(it.get('TDD_LWPRC'))),
        'close': close, 'cmp_prev': cmp_prev, 'base_price': close - cmp_prev,
        'volume': int(vol) if vol is not None else None,
        'value': _num(it.get('ACC_TRDVAL')),
        'shares': int(_num(it.get('LIST_SHRS')) or 0) or None,
        'market_cap': _num(it.get('MKTCAP')),
    }


def fetch_day(d: date, *, retries: int = 3) -> list[dict]:
    """KOSPI+KOSDAQ 하루치. 네트워크·HTTP·JSON 오류는 KrxFetchError (조용한 빈 리스트 금지)."""
    bas_dd = d.strftime('%Y%m%d')
    out: list[dict] = []
    for api_id, market in MARKETS:
        last_err = None
        for attempt in range(retries):
            try:
                r = requests.get(f'{KRX_BASE}/{api_id}', headers={'AUTH_KEY': _get_api_key()},
                                 params={'basDd': bas_dd}, timeout=30)
                r.raise_for_status()
                block = r.json().get('OutBlock_1')
                if block is None:
                    raise KrxFetchError(f'{api_id} {bas_dd}: OutBlock_1 없음')
                out.extend(x for x in (parse_item(it, market) for it in block) if x)
                last_err = None
                break
            except (requests.RequestException, ValueError, KrxFetchError) as e:
                last_err = e
                time.sleep(2 * (attempt + 1))
        if last_err is not None:
            raise KrxFetchError(f'{api_id} {bas_dd} 조회 실패: {last_err}') from last_err
        time.sleep(CALL_DELAY)
    return out


_COLS = ('ticker', 'market', 'open', 'high', 'low', 'close', 'cmp_prev', 'base_price',
         'volume', 'value', 'shares', 'market_cap')


def store_day(cur, d: date, rows: list[dict]) -> tuple[int, int]:
    """krx_daily_ohlcv 에 원본 저장 + krx_daily_snapshot 갱신.

    krx_daily_ohlcv 는 재작성하지 않는다 — 이미 있는 (ticker, date) 는 값만 대조해 다르면 센다.
    반환: (신규 행 수, 기존 행과 값이 다른 수).
    """
    cur.execute("SELECT ticker, close, cmp_prev FROM krx_daily_ohlcv WHERE date = %s", (d,))
    have = {t: (c, p) for t, c, p in cur.fetchall()}
    new = [r for r in rows if r['ticker'] not in have]
    diff = sum(1 for r in rows if r['ticker'] in have
               and have[r['ticker']] != (r['close'], r['cmp_prev']))
    if diff:
        log.warning('krx_daily_ohlcv %s: 기존 행과 값이 다른 종목 %d — 재작성하지 않음', d, diff)
    cur.executemany(
        f"INSERT INTO krx_daily_ohlcv (date, {', '.join(_COLS)}) "
        f"VALUES (%s, {', '.join(['%s'] * len(_COLS))}) ON CONFLICT (ticker, date) DO NOTHING",
        [(d, *[r[c] for c in _COLS]) for r in new],
    )
    # market_cap_ingest 가 읽는 기존 스냅샷 테이블도 같은 응답으로 채운다 (krx_daily_ingest.collect_date 와 동일 의미)
    cur.executemany(
        """
        INSERT INTO krx_daily_snapshot (ticker, date, market, shares, market_cap, close_price)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (ticker, date) DO UPDATE SET
            market = EXCLUDED.market, shares = EXCLUDED.shares,
            market_cap = EXCLUDED.market_cap, close_price = EXCLUDED.close_price
        """,
        [(r['ticker'], d, r['market'], r['shares'],
          int(r['market_cap']) if r['market_cap'] is not None else None, int(r['close']))
         for r in rows],
    )
    return len(new), diff


# ── 순수 계산 ────────────────────────────────────────────────────────────────

def factor(prev_close, base_price) -> Decimal:
    """수정계수 = 당일 기준가 / 전일 종가. 전일 종가가 0 이하이면 ValueError."""
    prev_close, base_price = Decimal(prev_close), Decimal(base_price)
    if prev_close <= 0:
        raise ValueError(f'전일 종가 {prev_close} — 계수 산출 불가')
    return base_price / prev_close


#: 호가 단위 (2023-01-25 개편, 유가·코스닥 공통): (가격 상한 미만, 단위)
_TICKS = ((2_000, 1), (5_000, 5), (20_000, 10), (50_000, 50), (200_000, 100), (500_000, 500))


def tick_size(price) -> Decimal:
    p = Decimal(price)
    for upper, tick in _TICKS:
        if p < upper:
            return Decimal(tick)
    return Decimal(1_000)


def event_factor(prev_close, base_price) -> Decimal:
    """수정계수. 기준가와 전일 종가의 차가 호가 단위 미만이면 1 (이벤트 아님).

    `[2026-12-17]` 전일 종가가 호가 단위에 맞지 않을 때(스팩 등, 예: 2,007원) KRX 는
    기준가를 호가 단위로 맞춘다(2,010원) → 계수 1.0015 가 매번 생긴다. 이를 수정
    이벤트로 보면 과거 이력에 반올림 오차를 곱하게 된다.
    """
    if abs(Decimal(base_price) - Decimal(prev_close)) < tick_size(prev_close):
        return Decimal(1)
    return factor(prev_close, base_price)


@dataclass(frozen=True)
class Event:
    date: date
    factor: Decimal
    kind: str            # 'normal' | 'anomaly'
    reason: str | None   # anomaly 사유


def classify_event(f: Decimal, prev_suspended: bool) -> tuple[str, str | None]:
    """계수 → ('none'|'normal'|'anomaly', 사유)."""
    if f == 1:
        return 'none', None
    if prev_suspended:
        return 'anomaly', 'after_suspension'
    if f > 1:
        return 'anomaly', 'factor_up'
    if f < Decimal(str(EXTREME_LOW)):
        return 'anomaly', 'extreme'
    return 'normal', None


def detect_events(series: list[dict], sessions: list[date]) -> list[Event]:
    """한 종목의 KRX 원본 행(날짜 오름차순) → 수정 이벤트 목록.

    sessions 는 같은 구간의 XKRX 거래일 전체. 연속한 두 거래일 사이에 행이 비면 'gap'.
    첫 행은 비교 대상이 없어 이벤트를 만들지 않는다.
    """
    idx = {d: i for i, d in enumerate(sessions)}
    events: list[Event] = []
    for prev, cur in zip(series, series[1:]):
        if idx.get(cur['date'], -1) - idx.get(prev['date'], -99) != 1:
            events.append(Event(cur['date'], Decimal(1), 'anomaly', 'gap'))
            continue
        f = event_factor(prev['close'], cur['base_price'])
        kind, reason = classify_event(f, prev_suspended=not prev.get('volume'))
        if kind != 'none':
            events.append(Event(cur['date'], f, kind, reason))
    return events


def adjust_series(series: list[dict], events: list[Event]) -> list[dict]:
    """KRX 원본 → 마지막 날 기준 수정주가 (price_history 행 형식).

    날짜 t 의 수정 계수 = t 이후 정상 이벤트 계수의 곱. 이상 이벤트가 있으면 호출자가
    먼저 걸러야 한다 (여기서는 ValueError).
    정지(거래량 0) 행은 기존 관례대로 시가=고가=저가=종가, volume·turnover NULL.
    거래량은 계수로 나눠 수정한다 — 거래대금(turnover = volume × close)은 불변.
    """
    if any(e.kind == 'anomaly' for e in events):
        raise ValueError('이상 이벤트가 있는 종목은 자동 수정하지 않는다')
    ev = {e.date: e.factor for e in events}
    out = []
    cum = Decimal(1)
    for r in reversed(series):
        close = r['close'] * cum
        suspended = not r.get('volume')
        o, h, l = ((close, close, close) if suspended else
                   tuple((r[k] * cum) if r[k] is not None else None for k in ('open', 'high', 'low')))
        vol = None if suspended else int((Decimal(r['volume']) / cum).to_integral_value())
        out.append({
            'ticker': r['ticker'], 'date': r['date'],
            'open': float(o) if o is not None else None,
            'high': float(h) if h is not None else None,
            'low': float(l) if l is not None else None,
            'close': float(close), 'adj_close': float(close),
            'volume': vol,
            'turnover': float(vol * close) if vol else None,
            'is_suspended': suspended,
        })
        if r['date'] in ev:
            cum *= ev[r['date']]
    out.reverse()
    return out


def load_series(cur, ticker: str, start: date, end: date) -> list[dict]:
    cur.execute(
        f"SELECT date, {', '.join(_COLS)} FROM krx_daily_ohlcv "
        "WHERE ticker = %s AND date BETWEEN %s AND %s ORDER BY date",
        (ticker, start, end),
    )
    names = ('date',) + _COLS
    return [dict(zip(names, row)) for row in cur.fetchall()]


def add_hold(cur, ticker: str, since: date, reason: str, detail: str) -> None:
    cur.execute(
        """
        INSERT INTO price_hold (ticker, since, reason, detail) VALUES (%s, %s, %s, %s)
        ON CONFLICT (ticker, since) DO NOTHING
        """,
        (ticker, since, reason, detail[:500]),
    )


def today_kst() -> date:
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo('Asia/Seoul')).date()
