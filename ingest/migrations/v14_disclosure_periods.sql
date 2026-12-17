-- Migration v14: 공시별 보고서 기간 (설계서 v1 §3.1·§3.6, 2026-12-17)
-- 기존 테이블에 열을 더하지 않고 새 테이블에 둔다 (설계서 결정).
--   period_year/period_month : 보고서명 (YYYY.MM). 파싱 실패 시 NULL
--   parsed_from              : 'report_nm' | 'rcept_dt'(파싱 실패, 접수일 역산)
-- 적용: python -m ingest.migrations.apply v14_disclosure_periods
CREATE TABLE IF NOT EXISTS disclosure_periods (
    rcept_no     TEXT PRIMARY KEY REFERENCES disclosures(rcept_no),
    period_year  INTEGER,
    period_month INTEGER,
    parsed_from  TEXT NOT NULL
);
