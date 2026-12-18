DROP TABLE IF EXISTS b3x_rows;
CREATE TABLE b3x_rows AS SELECT ticker, year, report_type, fs_div, account_nm, amount, original_amount,
  CASE WHEN original_amount=-amount THEN 'sign' WHEN abs(original_amount-amount)<1000 THEN 'round' ELSE 'other' END kind
FROM exp_rows WHERE mode IS NULL AND NOT in_b2;
SELECT kind, report_type, count(*), count(DISTINCT (ticker,year,report_type)) FROM b3x_rows GROUP BY 1,2 ORDER BY 1,2;
