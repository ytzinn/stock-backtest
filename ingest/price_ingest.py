"""
일별 OHLCV + 수정주가 + 거래대금 수집.

실행:
    python -m ingest.price_ingest                   # 증분 수집 (기본, KRX 공식 경로)
    python -m ingest.price_ingest --end 20261216    # end 명시 (기본 = 직전 XKRX 거래일, KST)
    python -m ingest.price_ingest --full            # pykrx 전종목 전체 이력 재수집 (구동작)

데이터 소스 (2026-12-17 사용자 승인 — 가격 원천 전환):
  증분 = KRX Open API 일별 OHLCV(공식, 비수정 → ingest.krx_ohlcv 가 수정계수 적용).
  2026-09-14 부터 pykrx(adjusted=True → 네이버 차트) 종가가 KRX 정규장 공식 종가와
  다르다. 그 이전 이력은 pykrx 값이 KRX 공식 종가와 일치한다(2026-01~09 실측).
  `--full` 만 pykrx 를 쓴다 — 명시 실행 전용.

증분 수집 원칙 (DRIFT-INGEST-001):
  과거 행 재작성은 REWRITE_REASONS 경로로만 일어난다.
  `[수정 2026-12-17]` 종전 증분은 겹침 구간(14일)의 **네이버 종가를 저장값과 대조**해
  어긋나면 전체 이력을 재수집했다. 9/14 이후 네이버 종가가 바뀌자 매일 1,600~1,900종목이
  전체 재작성됐다 — 서로 다른 원천을 대조한 것이 원인이다. 이제 수정 이벤트는
  **같은 원천(krx_daily_ohlcv)의 기준가 비율**로만 판정하고, 해당 종목 과거 행에
  계수를 곱한다(전체 재수집 없음). 이상 계수는 price_hold 로 보류한다.
"""
import argparse
import logging
from datetime import date, datetime, timedelta

from pykrx import stock as krx

from ingest import krx_ohlcv as K
from ingest.calendar_kr import previous_session, sessions
from ingest.connection import db_conn
from ingest.logging_config import configure_logging
from ingest.schema_guard import PRICE_INGEST, require_schema

configure_logging('price.log')
log = logging.getLogger(__name__)

DEFAULT_START = '20140101'
#: price_history 유효 시작일 = pykrx 지평 (2014-02-14 이전은 소스가 주지 않는다 — CLAUDE.md 데이터 지평).
#: 결측 검사는 이 날짜 이전을 오류로 보지 않는다 (2026-12-17 사용자 승인).
PRICE_VALID_FROM = date(2014, 2, 14)
#: KRX 공식 경로가 price_history 의 원천이 되는 첫 날. 이 날짜 이후 행만 'krx_official' 로 교체 가능.
KRX_OFFICIAL_FROM = date(2026, 9, 14)


def _today() -> str:
    return date.today().strftime('%Y%m%d')


def _fetch_df(ticker: str, start: str, end: str):
    """pykrx 조회. 실패·빈 결과 시 None."""
    try:
        df = krx.get_market_ohlcv_by_date(start, end, ticker, adjusted=True)
    except Exception as e:
        log.warning(f'{ticker} pykrx 조회 실패: {e}')
        return None
    if df is None or df.empty:
        return None
    return df


def _rows_from_df(ticker: str, df) -> list[tuple]:
    """pykrx DataFrame → price_history 행 튜플 목록."""
    rows = []
    for idx, row in df.iterrows():
        close  = float(row.get('종가', 0)) or None
        volume = int(row.get('거래량', 0)) if row.get('거래량') is not None else None
        if volume == 0:
            volume = None
        adj_close    = close
        turnover     = (volume * close) if (volume and close) else None
        is_suspended = volume is None
        rows.append((
            ticker,
            idx.date() if hasattr(idx, 'date') else idx,
            float(row.get('시가', 0)) or None,
            float(row.get('고가', 0)) or None,
            float(row.get('저가', 0)) or None,
            close,
            adj_close,
            volume,
            turnover,
            is_suspended,
        ))
    return rows


def _upsert_rows(rows: list[tuple]) -> int:
    if not rows:
        return 0
    with db_conn() as conn:
        cur = conn.cursor()
        cur.executemany(
            """
            INSERT INTO price_history
                (ticker, date, open, high, low, close, adj_close,
                 volume, turnover, is_suspended)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (ticker, date) DO UPDATE SET
                open         = EXCLUDED.open,
                high         = EXCLUDED.high,
                low          = EXCLUDED.low,
                close        = EXCLUDED.close,
                adj_close    = EXCLUDED.adj_close,
                volume       = EXCLUDED.volume,
                turnover     = EXCLUDED.turnover,
                is_suspended = EXCLUDED.is_suspended,
                updated_at   = now()          -- v11: 재작성 추적 (DRIFT-INGEST-001)
            """,
            rows,
        )
    return len(rows)


# 과거 행 재작성이 허용된 경로 (DRIFT-INGEST-001). 이 밖에서 부르면 거부한다.
#   full         — `--full` 명시 실행
#   adj_detected — 수정 이벤트 감지 (해당 종목만). 2026-12-17 부터 KRX 기준가 비율로 판정
#   new_ticker   — price_history 에 행이 없는 종목 (재작성이 아니라 최초 수집)
#   krx_official — 2026-09-14 이후 행을 KRX 공식 값으로 교체 (2026-12-17 사용자 승인,
#                  scripts/krx_price_switch.py 전용. KRX_OFFICIAL_FROM 이전 행은 거부)
REWRITE_REASONS = frozenset({'full', 'adj_detected', 'new_ticker', 'krx_official'})


def _check_rewrite(who: str, reason: str) -> None:
    if reason not in REWRITE_REASONS:
        raise ValueError(
            f'{who}: 과거 행 재작성은 {sorted(REWRITE_REASONS)} 경로에서만 허용된다 '
            f'(받은 값: {reason!r}) — DRIFT-INGEST-001'
        )


def collect_price_and_turnover(ticker: str, start: str = DEFAULT_START,
                                end: str | None = None, *,
                                rewrite_reason: str) -> int:
    """
    전체 구간 수집 → price_history upsert. **과거 행을 재작성한다.**

    `[강제 2026-08-22]` 종전에는 "--full 및 수정주가 조정 감지 시에만 호출할 것"이라는
    **주석 경고만** 있었고 코드가 강제하지 않았다. 그래서 delisting_ingest 가 조건 없이
    호출해 상폐종목 전 이력을 덮어쓰는 경로가 열려 있었다 — DRIFT-INGEST-001 위반이고,
    haircut 이 읽는 adj_close 가 실행 시점마다 달라진다.
    `stability_filter` 의 "DQ Gate 에서 이미 제거됨"(98일간 거짓)과 같은 유형이라,
    사실 주장을 주석에 두지 않고 **실행 시점 검사**로 옮겼다.

    rewrite_reason 은 기본값이 없다 — 호출자가 어느 허용 경로인지 명시해야 한다
    (규칙 함수의 on_insufficient 와 같은 원칙: 결정을 조용히 기본값에 맡기지 않는다).

    adjusted=True: open/high/low/close 전체가 동일 수정 계수 적용.
    adj_close = close (동일 값; 스키마 일관성 유지).
    반환: 저장된 행 수.
    """
    _check_rewrite(ticker, rewrite_reason)
    df = _fetch_df(ticker, start, end or _today())
    if df is None:
        return 0
    return _upsert_rows(_rows_from_df(ticker, df))


_PH_COLS = ('ticker', 'date', 'open', 'high', 'low', 'close', 'adj_close',
            'volume', 'turnover', 'is_suspended')


def _insert_new_rows(cur, rows: list[dict]) -> int:
    """새 날짜 행만 넣는다 (재작성 아님). 이미 있는 (ticker, date) 는 건드리지 않는다."""
    if not rows:
        return 0
    cur.executemany(
        f"INSERT INTO price_history ({', '.join(_PH_COLS)}) "
        f"VALUES ({', '.join(['%s'] * len(_PH_COLS))}) ON CONFLICT (ticker, date) DO NOTHING",
        [tuple(r[c] for c in _PH_COLS) for r in rows],
    )
    return len(rows)


def write_rows(cur, rows: list[dict], *, rewrite_reason: str) -> int:
    """price_history upsert (**재작성**). rewrite_reason 기본값 없음.

    'krx_official' 은 KRX_OFFICIAL_FROM 이후 날짜에만 허용한다 — 실행 시점 검사.
    """
    _check_rewrite('write_rows', rewrite_reason)
    if rewrite_reason == 'krx_official':
        early = [r for r in rows if r['date'] < KRX_OFFICIAL_FROM]
        if early:
            raise ValueError(
                f"krx_official 은 {KRX_OFFICIAL_FROM} 이후 행 교체 전용이다 — "
                f"{early[0]['ticker']} {early[0]['date']} 거부")
    if not rows:
        return 0
    sets = ', '.join(f'{c} = EXCLUDED.{c}' for c in _PH_COLS[2:])
    cur.executemany(
        f"INSERT INTO price_history ({', '.join(_PH_COLS)}) "
        f"VALUES ({', '.join(['%s'] * len(_PH_COLS))}) "
        f"ON CONFLICT (ticker, date) DO UPDATE SET {sets}, updated_at = now()",
        [tuple(r[c] for c in _PH_COLS) for r in rows],
    )
    return len(rows)


def rescale_history(cur, ticker: str, before: date, f, *, rewrite_reason: str) -> int:
    """수정 이벤트(계수 f) — ticker 의 before 이전 행 가격 × f, 거래량 ÷ f (거래대금 불변).

    전체 재수집 대신 같은 원천(KRX 기준가 비율)의 계수를 곱한다. **과거 행을 재작성한다.**
    """
    _check_rewrite(ticker, rewrite_reason)
    f = float(f)
    cur.execute(
        """
        UPDATE price_history SET
            open = open * %s, high = high * %s, low = low * %s,
            close = close * %s, adj_close = adj_close * %s,
            volume = CASE WHEN volume IS NULL THEN NULL ELSE ROUND(volume / %s) END,
            updated_at = now()
        WHERE ticker = %s AND date < %s
        """,
        (f, f, f, f, f, f, ticker, before),
    )
    return cur.rowcount


def plan_day(today: dict[str, dict], prev: dict[str, dict], have_history: set[str],
             holds: set[str]) -> dict:
    """하루치 결정 (순수 함수). **입력은 같은 원천(krx_daily_ohlcv)뿐이다** —
    price_history 에 저장된 값은 받지 않는다. 다른 원천끼리 대조해 재작성을 일으키던
    종전 결함(9/15~11/05 매일 1,600~1,900종목 전체 재작성)의 구조적 차단.

    반환: {'insert': [ticker], 'rescale': {ticker: f}, 'hold': {ticker: (reason, detail)},
          'skipped_hold': [ticker]}
    """
    out = {'insert': [], 'rescale': {}, 'hold': {}, 'skipped_hold': []}
    for t in sorted(today):
        r = today[t]
        if t in holds:
            out['skipped_hold'].append(t)
            continue
        p = prev.get(t)
        if p is None:
            if t in have_history:
                out['hold'][t] = ('gap', '직전 거래일 KRX 행 없음')
            else:
                out['insert'].append(t)          # 신규 상장
            continue
        f = K.event_factor(p['close'], r['base_price'])
        kind, reason = K.classify_event(f, prev_suspended=not p.get('volume'))
        if kind == 'anomaly':
            out['hold'][t] = (reason, f'factor={f:.6f} prev_close={p["close"]} base={r["base_price"]}')
            continue
        if kind == 'normal' and t in have_history:
            out['rescale'][t] = f
        out['insert'].append(t)
    return out


def active_tickers(cur) -> set[str]:
    """가격 수집 대상 = stocks.is_excluded = FALSE (종전 pykrx 경로와 같은 범위)."""
    cur.execute("SELECT ticker FROM stocks WHERE is_excluded = FALSE")
    return {r[0] for r in cur.fetchall()}


def active_holds(cur) -> set[str]:
    """활성 보류 종목 (price_hold.resolved_at IS NULL). 이 종목들은 새 행을 쓰지 않는다."""
    cur.execute("SELECT DISTINCT ticker FROM price_hold WHERE resolved_at IS NULL")
    return {r[0] for r in cur.fetchall()}


def _krx_day(cur, d: date) -> dict[str, dict]:
    cur.execute(f"SELECT date, {', '.join(K._COLS)} FROM krx_daily_ohlcv WHERE date = %s", (d,))
    names = ('date',) + K._COLS
    return {row[1]: dict(zip(names, row)) for row in cur.fetchall()}


def apply_day(cur, d: date, prev_d: date) -> dict:
    """krx_daily_ohlcv 의 d 를 price_history 에 반영. 이미 반영된 날이면 아무것도 하지 않는다(멱등)."""
    cur.execute("SELECT 1 FROM price_history WHERE date = %s LIMIT 1", (d,))
    if cur.fetchone():
        log.info(f'{d}: price_history 에 이미 있음 — 건너뜀')
        return {'date': str(d), 'skipped': True}
    active = active_tickers(cur)
    today = {t: r for t, r in _krx_day(cur, d).items() if t in active}
    prev = _krx_day(cur, prev_d)
    cur.execute("SELECT DISTINCT ticker FROM price_history WHERE ticker = ANY(%s)", (list(today),))
    have = {r[0] for r in cur.fetchall()}
    plan = plan_day(today, prev, have, active_holds(cur))
    for t, f in plan['rescale'].items():
        n = rescale_history(cur, t, d, f, rewrite_reason='adj_detected')
        log.info(f'{t} 수정 이벤트 {d} (계수 {float(f):.6f}) — 과거 {n}행 조정')
    for t, (reason, detail) in plan['hold'].items():
        K.add_hold(cur, t, d, reason, detail)
        log.warning(f'{t} {d} 보류 ({reason}): {detail}')
    rows = []
    cur.execute("SELECT ticker, MAX(date) FROM price_history WHERE ticker = ANY(%s) GROUP BY 1",
                (plan['insert'],))
    last_ph = dict(cur.fetchall())
    for t in plan['insert']:
        if t in have and last_ph.get(t) is not None and last_ph[t] < prev_d:
            # 꼬리 결측: 이력이 전 거래일보다 먼저 끊겼다 (2026-12-17 0011T0 — stocks 에서 빠졌다가 재등록).
            # 오늘 행만 붙이면 그 사이가 조용히 비므로, 같은 원천으로 빈 날을 채우거나 보류한다.
            gap_days = sessions(last_ph[t] + timedelta(days=1), d)
            s = K.load_series(cur, t, gap_days[0], d)
            anchor = K.load_series(cur, t, last_ph[t], last_ph[t])
            if not anchor or [r['date'] for r in s] != gap_days:
                K.add_hold(cur, t, gap_days[0], 'gap',
                           f'price_history {last_ph[t]} 이후 공백, krx_daily_ohlcv 원본 부족 — scripts/fill_price_gaps.py')
                log.warning(f'{t} 꼬리 결측 {gap_days[0]}~{d} — 원본 부족으로 보류')
                continue
            ev = K.detect_events([*anchor, *s], sessions(last_ph[t], d))
            if ev:
                K.add_hold(cur, t, gap_days[0], 'gap',
                           f'공백 구간 안 수정 이벤트 {[(str(e.date), str(e.factor)) for e in ev]}')
                continue
            rows.extend(K.adjust_series(s, []))
            log.info(f'{t} 꼬리 결측 {len(s)}일 채움 ({gap_days[0]}~{d})')
            continue
        if t in have:
            rows.append(K.adjust_series([today[t]], [])[0])
            continue
        # 이력 없는 활성 종목 (신규 상장·stocks 신규 편입): krx_daily_ohlcv 에 있는 구간 전체.
        # 재작성이 아니라 최초 수집이다 ('new_ticker'). 그 구간에 이상 계수가 있으면 보류.
        cur.execute("SELECT MIN(date) FROM krx_daily_ohlcv WHERE ticker = %s", (t,))
        first = cur.fetchone()[0]
        s = K.load_series(cur, t, first, d)
        ev = K.detect_events(s, sessions(first, d))
        bad = [e for e in ev if e.kind == 'anomaly']
        if bad:
            K.add_hold(cur, t, bad[0].date, bad[0].reason, f'신규 이력 구간 factor={bad[0].factor:.6f}')
            continue
        rows.extend(K.adjust_series(s, ev))
    n = _insert_new_rows(cur, rows)
    return {'date': str(d), 'inserted': n, 'rescaled': sorted(plan['rescale']),
            'held_new': sorted(plan['hold']), 'held_skipped': len(plan['skipped_hold'])}


def days_to_collect(last: date, end: date) -> list[date]:
    """수집할 거래일 = 원본 마지막 날 다음 ~ end 의 XKRX 거래일 **전부**.

    전날 수집이 실패했거나(잠금 대기 초과 등) 며칠을 걸렀으면, 다음 실행이 빠진 날을 모두 채운다.
    날짜별로 커밋하므로 중간 실패 뒤에도 실패한 날부터 이어 간다.
    """
    return sessions(last + timedelta(days=1), end)


def ingest_incremental_krx(end: date) -> list[dict]:
    """KRX 공식 경로 증분: krx_daily_ohlcv 마지막 날 이후 ~ end 의 XKRX 거래일.

    거래일인데 KRX 가 0행이면 KrxDataNotReady (휴장으로 오인해 건너뛰지 않는다).
    같은 원천 겹침 대조: 마지막 저장일을 다시 받아 값이 다르면 경고만 (재작성 없음).
    """
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT MAX(date) FROM krx_daily_ohlcv")
        last = cur.fetchone()[0]
    if last is None:
        raise RuntimeError('krx_daily_ohlcv 가 비어 있다 — scripts/krx_price_switch.py 를 먼저 실행')
    days = days_to_collect(last, end)
    log.info(f'가격 증분 (KRX 공식): {len(days)}개 거래일 ({last} 다음 ~ {end})')
    with db_conn() as conn:
        _, diff = K.store_day(conn.cursor(), last, K.fetch_day(last))
    results = []
    prev_d = last
    for d in days:
        rows = K.fetch_day(d)
        if not rows:
            raise K.KrxDataNotReady(f'{d} 는 XKRX 거래일인데 KRX 응답 0행 — 미게시')
        with db_conn() as conn:
            cur = conn.cursor()
            K.store_day(cur, d, rows)
            res = apply_day(cur, d, prev_d)
        res['overlap_diff'] = diff
        log.info(f'  {res}')
        results.append(res)
        prev_d = d
    log.info('가격 증분 수집 완료')
    return results


def ingest_full_pykrx(start: str = DEFAULT_START) -> None:
    """`--full` 전용: pykrx 전종목 전체 이력 재수집. **전 종목 과거 행 재작성.**

    ⚠️ 2026-09-14 이후 pykrx 종가는 KRX 공식 종가가 아니다 — 실행하면 그 구간이 다시 오염된다.
    """
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT ticker FROM stocks WHERE is_excluded = FALSE ORDER BY ticker")
        tickers = [r[0] for r in cur.fetchall()]
    log.info(f'가격 전체 재수집 (--full, pykrx): {len(tickers)}개 종목, {start}~')
    for i, ticker in enumerate(tickers, 1):
        n = collect_price_and_turnover(ticker, start=start, rewrite_reason='full')
        if i % 100 == 0:
            log.info(f'  진행: {i}/{len(tickers)}  {ticker} ({n}행)')
    log.info('가격 수집 완료')


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--skip-if-done', action='store_true',
                        help='호환용. KRX 경로는 날짜 단위로 멱등이라 별도 동작 없음')
    parser.add_argument('--end', default=None,
                        help='YYYYMMDD. 기본 = 직전 XKRX 거래일 (KST 기준)')
    parser.add_argument('--full',         action='store_true',
                        help='pykrx 전종목 전체 이력 재수집 (과거 행 재작성 — 구 동작)')
    parser.add_argument('--from',         dest='start', default=DEFAULT_START,
                        help='--full 재수집 시작일 (기본 20140101)')
    args = parser.parse_args()

    require_schema(PRICE_INGEST, who='price_ingest')

    if args.full:
        ingest_full_pykrx(start=args.start)
        return
    end = (datetime.strptime(args.end, '%Y%m%d').date() if args.end
           else previous_session(K.today_kst()))
    ingest_incremental_krx(end)


if __name__ == '__main__':
    main()
