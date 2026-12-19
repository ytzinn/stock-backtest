-- 1차 재빌드 뒤: 새로 읽히는 종전 원본값(로그 없음·b2 밖) = 임시 DB b3x_rows 와 같은 정의.
\set ON_ERROR_STOP on
DROP TABLE IF EXISTS pitfix_audit.exp_rows, pitfix_audit.b3x_rows;
CREATE TABLE pitfix_audit.exp_rows AS
SELECT p.ticker,p.year,p.report_type,p.fs_div,p.account_nm,p.amount,p.original_amount,
  (SELECT mode FROM original_amount_log l WHERE l.ticker=p.ticker AND l.year=p.year AND l.report_type=p.report_type AND l.fs_div=p.fs_div AND l.account_nm=p.account_nm ORDER BY written_at DESC LIMIT 1) mode,
  EXISTS (SELECT 1 FROM pitfix_audit.b2_rows b WHERE b.ticker=p.ticker AND b.year=p.year AND b.report_type=p.report_type AND b.fs_div=p.fs_div AND b.account_nm=p.account_nm) in_b2
FROM financials_pit p WHERE p.amendment_from IS NOT NULL AND p.original_amount IS NOT NULL AND p.original_amount<>p.amount;
CREATE TABLE pitfix_audit.b3x_rows AS SELECT ticker, year, report_type, fs_div, account_nm, amount, original_amount,
  CASE WHEN original_amount=-amount THEN 'sign' WHEN abs(original_amount-amount)<1000 THEN 'round' ELSE 'other' END kind
FROM pitfix_audit.exp_rows WHERE mode IS NULL AND NOT in_b2;
SELECT kind, report_type, count(*) FROM pitfix_audit.b3x_rows GROUP BY 1,2 ORDER BY 1,2;
