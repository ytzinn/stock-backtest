\pset footer off
DROP TABLE IF EXISTS exp_rows;
CREATE TABLE exp_rows AS
SELECT p.ticker,p.year,p.report_type,p.fs_div,p.account_nm,p.amount,p.original_amount,
  (SELECT mode FROM original_amount_log l WHERE l.ticker=p.ticker AND l.year=p.year AND l.report_type=p.report_type AND l.fs_div=p.fs_div AND l.account_nm=p.account_nm ORDER BY written_at DESC LIMIT 1) mode,
  EXISTS (SELECT 1 FROM b2_rows b WHERE b.ticker=p.ticker AND b.year=p.year AND b.report_type=p.report_type AND b.fs_div=p.fs_div AND b.account_nm=p.account_nm) in_b2
FROM financials_pit p WHERE p.amendment_from IS NOT NULL AND p.original_amount IS NOT NULL AND p.original_amount<>p.amount;
SELECT report_type, COALESCE(mode,'pre_existing') src, in_b2, count(*) rows_, count(DISTINCT (ticker,year,report_type)) keys_, count(*) FILTER (WHERE account_nm='자본총계') equity
FROM exp_rows GROUP BY 1,2,3 ORDER BY 1,2,3;
