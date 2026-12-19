-- 적용 전(재분류 전) 상태에서 부록 B.3 판정 대상 = 임시 DB b2_rows 와 같은 정의. 스키마 pitfix_audit.
\set ON_ERROR_STOP on
CREATE SCHEMA IF NOT EXISTS pitfix_audit;
DROP TABLE IF EXISTS pitfix_audit.b2_rows;
CREATE TABLE pitfix_audit.b2_rows AS
SELECT ticker, year, report_type, fs_div, account_nm, amount, original_amount,
       CASE WHEN original_amount = -amount THEN 'sign' WHEN abs(original_amount - amount) < 1000 THEN 'round' ELSE 'other' END AS kind
FROM financials_pit WHERE amendment_from IS NOT NULL AND original_amount IS NOT NULL AND original_amount <> amount;
SELECT kind, report_type, count(*) FROM pitfix_audit.b2_rows GROUP BY 1,2 ORDER BY 1,2;
