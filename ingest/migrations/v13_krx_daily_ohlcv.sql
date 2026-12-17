-- Migration v13: krx_daily_ohlcv — KRX Open API 일별 OHLCV 원본(비수정)
-- 적용: python -m ingest.migrations.apply v13_krx_daily_ohlcv
--   (운영 5433 · 섀도우 5436 양쪽)
--
-- 배경 (2026-12-17 사용자 승인): 2026-09-14 부터 pykrx(adjusted=True → 네이버 차트)·키움
-- ka10081 의 종가가 KRX 정규장 공식 종가와 다르다. KRX Open API(stk_bydd_trd·ksq_bydd_trd)
-- 종가는 다음 날 기준가(종가 − 전일대비)와 100% 일치하는 공식 종가다.
-- 가격 원천을 이 API 로 바꾸고, 수정주가는 기준가 비율(base_price / 전일 close)을 누적해 만든다.
--
-- 이 테이블은 **원본 그대로**다. 수정·재작성하지 않는다 — 같은 날짜를 다시 받으면
-- 값이 같아야 하며(공식 확정치), 다르면 적재 코드가 경고만 남긴다.
-- 정지 종목: KRX 는 시가·고가·저가 0, 종가 = 직전 종가, 전일대비 0, 거래량 0 으로 준다.

CREATE TABLE IF NOT EXISTS krx_daily_ohlcv (
    ticker      TEXT    NOT NULL,
    date        DATE    NOT NULL,
    market      TEXT    NOT NULL,         -- KOSPI | KOSDAQ
    open        NUMERIC,                  -- 0 은 NULL 로 저장 (정지)
    high        NUMERIC,
    low         NUMERIC,
    close       NUMERIC NOT NULL,         -- TDD_CLSPRC (정규장 공식 종가)
    cmp_prev    NUMERIC NOT NULL,         -- CMPPREVDD_PRC (전일대비)
    base_price  NUMERIC NOT NULL,         -- close - cmp_prev = 당일 기준가
    volume      BIGINT,                   -- ACC_TRDVOL
    value       NUMERIC,                  -- ACC_TRDVAL (원)
    shares      BIGINT,                   -- LIST_SHRS
    market_cap  NUMERIC,                  -- MKTCAP
    fetched_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ticker, date)
);

CREATE INDEX IF NOT EXISTS idx_krx_daily_ohlcv_date ON krx_daily_ohlcv (date);

-- 수정계수 이상 종목 보류 목록. 감자·병합·거래재개 등 기준가 재평가는 자동 처리하지 않는다.
-- 보류 중(resolved_at IS NULL)인 종목은 price_history 에 새 행을 쓰지 않는다 —
-- 이상 계수를 건너뛰고 다음 날 행을 붙이면 조용한 가격 점프가 생긴다.
CREATE TABLE IF NOT EXISTS price_hold (
    ticker       TEXT        NOT NULL,
    since        DATE        NOT NULL,     -- 이상이 관측된 거래일
    reason       TEXT        NOT NULL,     -- factor_up | after_suspension | extreme | anchor_mismatch | gap
    detail       TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at  TIMESTAMPTZ,
    resolution   TEXT,
    PRIMARY KEY (ticker, since)
);

COMMENT ON TABLE krx_daily_ohlcv IS
    'KRX Open API 일별 OHLCV 원본(비수정). price_history 의 2026-09-14 이후 원천. 재작성 금지.';
COMMENT ON COLUMN krx_daily_ohlcv.base_price IS
    '당일 기준가 = close - cmp_prev. base_price / 전일 close ≠ 1 이면 권리락·분할·병합 등 수정 이벤트.';
