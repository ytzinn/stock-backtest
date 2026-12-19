"""
일별 수집 상태 → status/data_freshness.json (2026-12-17 사용자 승인).

    python -m ingest.data_freshness before --state /tmp/x.json        # 수집 전 기준점 저장
    python -m ingest.data_freshness after  --state /tmp/x.json --end 20261216 [--error "..."]
    python -m ingest.data_freshness scan   --from 20260717 --end 20260907        # 구간 결측 검사 (읽기만)

price_history 유효 시작일 = PRICE_VALID_FROM (2014-02-14, pykrx 지평). 그 이전 결측은 오류가 아니다.

after 는 JSON 을 쓰고, 알림이 필요한 줄을 stdout 에 출력한다 (없으면 빈 출력 → 알림 없음):
  - 오류가 있었다
  - price_history 가 직전 거래일보다 2거래일 이상 뒤처졌다
  - 수정 이벤트로 과거 행을 조정한 종목이 있다 (종목 수 1줄)
  - 새로 보류된 종목이 있다 (price_hold)
  - 그날 KRX 거래가 있는데 price_history 행이 없는 활성 종목이 있다 (오류로 기록)
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import date, datetime, timezone
from pathlib import Path

from ingest.calendar_kr import previous_session, sessions
from ingest.connection import db_conn
from ingest.krx_ohlcv import today_kst
from ingest.price_ingest import PRICE_VALID_FROM

OUT = Path(__file__).resolve().parents[1] / 'status' / 'data_freshness.json'

#: (테이블, 날짜 열, 시각 열 또는 None)
TABLES = (
    ('price_history', 'date', 'updated_at'),
    ('market_cap_history', 'date', 'updated_at'),
    ('krx_daily_ohlcv', 'date', 'fetched_at'),
    ('krx_daily_snapshot', 'date', None),
    ('stock_listing_events', 'delisted_date', None),
    ('financials_pit', 'available_from', None),
    ('disclosures', 'rcept_dt', None),
)


def scan_gaps(cur, start: date, end: date) -> list[tuple]:
    """start~end 전 구간 결측 검사 (스냅샷에 상장 행이 있는데 price_history 행이 없는 활성 종목·날짜, 활성 보류 제외).

    PRICE_VALID_FROM(2014-02-14, pykrx 지평) 이전은 제외한다. 거래량은 krx_daily_ohlcv 에 있을 때만 붙는다.
    반환: (ticker, date, volume|None)
    """
    cur.execute(
        """
        SELECT s.ticker, s.date, k.volume FROM krx_daily_snapshot s
        JOIN stocks st ON st.ticker = s.ticker AND st.is_excluded = FALSE
        LEFT JOIN krx_daily_ohlcv k ON k.ticker = s.ticker AND k.date = s.date
        WHERE s.date BETWEEN %s AND %s AND s.date >= %s
          AND NOT EXISTS (SELECT 1 FROM price_history p WHERE p.ticker = s.ticker AND p.date = s.date)
          AND NOT EXISTS (SELECT 1 FROM price_hold h WHERE h.ticker = s.ticker AND h.resolved_at IS NULL)
        ORDER BY 1, 2
        """,
        (start, end, PRICE_VALID_FROM),
    )
    return cur.fetchall()


def price_gaps_on(cur, d: date) -> list[str]:
    """d 에 KRX 거래(거래량 > 0)가 있는데 price_history 행이 없는 활성 종목 (활성 보류 제외).

    2026-12-17 전수 검사에서 0011T0·047820 이 거래가 있는 날 가격 행 없이 지나간 것을 찾았다 —
    stocks 미등록 등 수집 범위 결함은 오류 없이 조용히 지나간다. 매일 그날 기준으로 확인한다.
    """
    cur.execute(
        """
        SELECT k.ticker FROM krx_daily_ohlcv k
        JOIN stocks s ON s.ticker = k.ticker AND s.is_excluded = FALSE
        WHERE k.date = %s AND k.date >= %s AND k.volume > 0
          AND NOT EXISTS (SELECT 1 FROM price_history p WHERE p.ticker = k.ticker AND p.date = k.date)
          AND NOT EXISTS (SELECT 1 FROM price_hold h WHERE h.ticker = k.ticker AND h.resolved_at IS NULL)
        ORDER BY k.ticker
        """,
        (d, PRICE_VALID_FROM),
    )
    return [r[0] for r in cur.fetchall()]


def _state(cur) -> dict:
    out = {}
    for t, dcol, _ in TABLES:
        cur.execute(f'SELECT MAX({dcol}), COUNT(*) FROM {t}')
        mx, n = cur.fetchone()
        out[t] = {'last_date': str(mx) if mx else None, 'rows': n}
    cur.execute('SELECT COALESCE(MAX(id), 0) FROM stock_listing_events')
    out['stock_listing_events']['max_id'] = cur.fetchone()[0]
    cur.execute('SELECT COUNT(*) FROM price_hold WHERE resolved_at IS NULL')
    out['_holds_active'] = cur.fetchone()[0]
    return out


def before(state_path: str) -> None:
    with db_conn() as conn:
        s = _state(conn.cursor())
    s['_run_started_at'] = datetime.now(timezone.utc).isoformat()
    Path(state_path).write_text(json.dumps(s), encoding='utf-8')


def after(state_path: str, end: date, errors: list[str]) -> list[str]:
    b = json.loads(Path(state_path).read_text(encoding='utf-8'))
    t0 = b['_run_started_at']
    with db_conn() as conn:
        cur = conn.cursor()
        a = _state(cur)
        tables = {}
        for t, dcol, tcol in TABLES:
            prev_last = b[t]['last_date']
            rec = {'last_date': a[t]['last_date'], 'rows': a[t]['rows'],
                   'rows_added': a[t]['rows'] - b[t]['rows']}
            if tcol and prev_last:
                cur.execute(f'SELECT COUNT(*) FROM {t} WHERE {tcol} >= %s AND {dcol} <= %s', (t0, prev_last))
                rec['past_rows_rewritten'] = cur.fetchone()[0]
            tables[t] = rec
        cur.execute('SELECT DISTINCT ticker FROM price_history WHERE updated_at >= %s AND date <= %s ORDER BY 1',
                    (t0, b['price_history']['last_date']))
        rescaled_tickers = [r[0] for r in cur.fetchall()]
        rescaled = len(rescaled_tickers)
        rescaled_events = rescale_events(cur, rescaled_tickers, b['price_history']['last_date'], end)
        cur.execute('SELECT ticker, since, reason FROM price_hold WHERE created_at >= %s ORDER BY ticker', (t0,))
        new_holds = [(r[0], str(r[1]), r[2]) for r in cur.fetchall()]
        cur.execute("""
            SELECT h.ticker, MIN(h.since), MIN(h.reason), MAX(p.date)
            FROM price_hold h LEFT JOIN price_history p ON p.ticker = h.ticker
            WHERE h.resolved_at IS NULL GROUP BY h.ticker ORDER BY h.ticker""")
        holds_list = [{'ticker': t, 'since': str(s_), 'reason': r, 'price_last_date': str(pl) if pl else None}
                      for t, s_, r, pl in cur.fetchall()]
        gaps = price_gaps_on(cur, end)
        cur.execute('SELECT COUNT(*) FROM stock_listing_events WHERE id > %s', (b['stock_listing_events']['max_id'],))
        tables['stock_listing_events']['rows_added'] = cur.fetchone()[0]

    if gaps:
        errors = errors + [f'가격 결측 {len(gaps)}종목 ({end}, KRX 거래 있음·price_history 없음·보류 아님): '
                           + ', '.join(gaps[:10])]
    last = date.fromisoformat(tables['price_history']['last_date'])
    lag = len(sessions(last, end)) - 1 if end > last else 0
    doc = {
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'run_started_at': t0, 'target_end': str(end),
        'price_lag_sessions': lag,
        'price_tickers_rescaled': rescaled,
        'price_rescaled': [{'ticker': t, 'date': d_, 'factor': f} for t, d_, f in rescaled_events],
        'price_holds_active': a['_holds_active'], 'price_holds_new': new_holds,
        'price_holds': {
            'meaning': '가격 결측(데이터 보류) — 수정계수 이상으로 적재를 멈춘 종목. '
                       '상장폐지·거래정지가 아니다. 이 종목의 price_last_date 이후 가격 부재를 '
                       '수익률 0·상폐·정지로 해석하지 말 것 (연구 run_meta 에 그대로 옮길 것)',
            'tickers': holds_list,
        },
        'price_gaps_end': gaps,
        'tables': tables, 'errors': errors,
        'note': 'financials_pit·disclosures 수집은 정지 중 (PIT-A/B 설계서 처리 전, 2026-12-17)',
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix('.tmp')
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, OUT)

    return run_messages(errors, lag, last, end, rescaled_tickers, rescaled_events, new_holds)


def rescale_events(cur, tickers: list[str], prev_last: str, end: date) -> list[tuple[str, str, str]]:
    """이번 실행에서 과거 행이 바뀐 종목의 수정 이벤트 (ticker, 날짜, 계수 문자열). 계수 = 기준가 ÷ 직전 KRX 종가."""
    if not tickers:
        return []
    cur.execute(
        """
        SELECT ticker, date, base_price / prev_close FROM (
            SELECT ticker, date, base_price,
                   LAG(close) OVER (PARTITION BY ticker ORDER BY date) AS prev_close
            FROM krx_daily_ohlcv WHERE ticker = ANY(%s) AND date <= %s
              AND date >= %s::date - 30) x
        WHERE date > %s AND prev_close IS NOT NULL AND base_price <> prev_close
        ORDER BY ticker, date
        """,
        (tickers, end, prev_last, prev_last),
    )
    return [(t, str(d_), f'{f:.6f}') for t, d_, f in cur.fetchall()]


def run_messages(errors: list[str], lag: int, last: date, end: date, rescaled_tickers: list[str],
                 rescaled_events: list[tuple[str, str, str]], new_holds: list[tuple[str, str, str]]) -> list[str]:
    """알림 본문 줄들 (머리말은 ingest.alerts 가 붙인다). 종목은 코드로 적는다 — 형식은 tests/oracle/test_alerts.py."""
    msgs = []
    if errors:
        msgs.append('수집 실패: ' + ' / '.join(errors)[:300])
    if lag >= 2:
        msgs.append(f'가격 갱신 지연: 마지막 {last}, 목표 {end} 대비 {lag}거래일')
    if rescaled_tickers:
        ev = {}
        for t, d_, f in rescaled_events:
            ev.setdefault(t, []).append(f'{d_} ×{f}')
        msgs.append(f'수정주가 조정 {len(rescaled_tickers)}종목: ' +
                    ', '.join(f"{t}({'; '.join(ev[t])})" if t in ev else t for t in rescaled_tickers[:8]))
    if new_holds:
        msgs.append(f'가격 보류 신규 {len(new_holds)}종목: ' +
                    ', '.join(f'{t}({d_} {r})' for t, d_, r in new_holds[:8]))
    return msgs


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('phase', choices=['before', 'after', 'scan'])
    ap.add_argument('--state', default=None)
    ap.add_argument('--from', dest='start', default=None, help='scan: YYYYMMDD')
    ap.add_argument('--end', default=None)
    ap.add_argument('--error', action='append', default=[])
    a = ap.parse_args()
    if a.phase == 'scan':
        st = datetime.strptime(a.start, '%Y%m%d').date()
        en = datetime.strptime(a.end, '%Y%m%d').date()
        with db_conn() as conn:
            rows = scan_gaps(conn.cursor(), st, en)
        by: dict = {}
        for t, d_, v in rows:
            by.setdefault(t, []).append((d_, v))
        print(f'결측 {len(rows)}쌍, {len(by)}종목 ({st}~{en}, 유효 시작 {PRICE_VALID_FROM})')
        for t, xs in by.items():
            print(t, len(xs), xs[0][0], xs[-1][0], '거래>0', sum(1 for _, v in xs if v), '정지0', sum(1 for _, v in xs if v == 0),
                  '거래량미상', sum(1 for _, v in xs if v is None))
        return
    if a.phase == 'before':
        before(a.state)
        return
    end = (datetime.strptime(a.end, '%Y%m%d').date() if a.end else previous_session(today_kst()))
    for m in after(a.state, end, [e for e in a.error if e]):
        print(m)


if __name__ == '__main__':
    main()
