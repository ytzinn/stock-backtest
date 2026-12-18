-- 2단계 준비: 마이그레이션 v14·v15 + 변경 전 사본
\set ON_ERROR_STOP on
SELECT name FROM _scratch_marker;
\i /work/v14_disclosure_periods.sql
\i /work/v15_original_amount_log.sql
DROP TABLE IF EXISTS b_financials_pit, b_universe_gate_pit, b_disclosures, b_fin_orig;
CREATE TABLE b_financials_pit AS SELECT * FROM financials_pit;
CREATE TABLE b_universe_gate_pit AS SELECT * FROM universe_gate_pit;
CREATE TABLE b_disclosures AS SELECT * FROM disclosures;
CREATE TABLE b_fin_orig AS SELECT id, ticker, year, report_type, fs_div, account_nm, amount, original_amount FROM financials;
CREATE INDEX ON b_financials_pit (ticker, year, report_type, fs_div, account_nm);
CREATE INDEX ON b_fin_orig (id);
CREATE INDEX IF NOT EXISTS idx_fin_key ON financials (ticker, year, report_type);
CREATE INDEX IF NOT EXISTS idx_disc_key ON disclosures (ticker, year, report_type);
-- 부록 B.2 재현 (변경 전, 읽힘 = financials_pit amendment_from 있음, 원본 ≠ 정정)
DROP TABLE IF EXISTS b2_rows;
CREATE TABLE b2_rows AS
SELECT ticker, year, report_type, fs_div, account_nm, amount, original_amount,
       CASE WHEN original_amount = -amount THEN 'sign'
            WHEN abs(original_amount - amount) < 1000 THEN 'round'
            ELSE 'other' END AS kind
FROM financials_pit
WHERE amendment_from IS NOT NULL AND original_amount IS NOT NULL AND original_amount <> amount;
SELECT kind, report_type, count(*) rows_, count(DISTINCT (ticker,year,report_type)) keys_ FROM b2_rows GROUP BY 1,2 ORDER BY 1,2;
SELECT kind, account_nm, count(*) FROM b2_rows WHERE kind='other' GROUP BY 1,2 ORDER BY 3 DESC LIMIT 6;
