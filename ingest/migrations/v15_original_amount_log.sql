-- Migration v15: original_amount 채움·재추출 기록 (설계서 v1 §3.4·부록 B.3, 2026-12-17)
-- original_amount 를 쓸 때마다 한 행. 부록 B.3-4 "재추출 전후 표를 남긴다" 의 원천.
--   mode        : 'fill'(NULL 칸 채움) | 'reextract'(해석 오류 판정 칸 재추출)
--   xbrl_value  : 파서가 읽은 값(스케일 나눈 뒤), decimals : XBRL 정밀도
--   reconciled  : 반올림 허용 오차 안이라 저장값(amount)으로 맞췄는가
CREATE TABLE IF NOT EXISTS original_amount_log (
    id           BIGSERIAL PRIMARY KEY,
    ticker       TEXT    NOT NULL,
    year         INTEGER NOT NULL,
    report_type  TEXT    NOT NULL,
    fs_div       TEXT    NOT NULL,
    account_nm   TEXT    NOT NULL,
    rcept_no     TEXT    NOT NULL,
    xbrl_local   TEXT,
    decimals     INTEGER,
    xbrl_value   NUMERIC,
    before_value NUMERIC,
    after_value  NUMERIC,
    reconciled   BOOLEAN NOT NULL DEFAULT FALSE,
    mode         TEXT    NOT NULL,
    reason       TEXT    NOT NULL,
    written_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_original_amount_log_key
    ON original_amount_log (ticker, year, report_type, fs_div, account_nm);
