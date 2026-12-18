\pset footer off
-- 키 = financials_pit 의 (ticker, year, report_type). 날짜 시나리오별 산출 → 이전(b_financials_pit) 대비
DROP TABLE IF EXISTS k_before, k_dates;
CREATE TABLE k_before AS SELECT DISTINCT ticker, year, report_type, available_from af, amendment_from am, fallback_used fb FROM b_financials_pit;
CREATE TABLE k_dates AS
WITH d AS (SELECT d.*, (s.rcept_no IS NOT NULL) ins33, COALESCE(report_nm,'') LIKE '%연장신고서%' ext
           FROM disclosures d LEFT JOIN s33_inserted s USING (rcept_no)),
agg AS (SELECT ticker, year, report_type,
  min(rcept_dt) FILTER (WHERE NOT ins33) af_b, max(rcept_dt) FILTER (WHERE NOT ins33 AND is_amendment) am_b,
  min(rcept_dt) FILTER (WHERE NOT ins33 AND NOT ext) af_c, max(rcept_dt) FILTER (WHERE NOT ins33 AND is_amendment AND NOT ext) am_c,
  min(rcept_dt) FILTER (WHERE NOT ext) af_d, max(rcept_dt) FILTER (WHERE is_amendment AND NOT ext) am_d
  FROM d GROUP BY 1,2,3)
SELECT k.*, a.af_b, CASE WHEN a.am_b > a.af_b THEN a.am_b END am_b, a.af_c, CASE WHEN a.am_c > a.af_c THEN a.am_c END am_c,
       a.af_d, CASE WHEN a.am_d > a.af_d THEN a.am_d END am_d
FROM k_before k LEFT JOIN agg a USING (ticker, year, report_type);
-- fallback (공시 없음) 날짜는 pit_loader.FALLBACK_OFFSET 과 같게
UPDATE k_dates SET af_b = CASE report_type WHEN 'FY' THEN make_date(year+1,4,5) WHEN 'H1' THEN make_date(year,8,19) WHEN 'Q1' THEN make_date(year,5,20) ELSE make_date(year,11,19) END WHERE af_b IS NULL;
UPDATE k_dates SET af_c = CASE report_type WHEN 'FY' THEN make_date(year+1,4,5) WHEN 'H1' THEN make_date(year,8,19) WHEN 'Q1' THEN make_date(year,5,20) ELSE make_date(year,11,19) END WHERE af_c IS NULL;
UPDATE k_dates SET af_d = CASE report_type WHEN 'FY' THEN make_date(year+1,4,5) WHEN 'H1' THEN make_date(year,8,19) WHEN 'Q1' THEN make_date(year,5,20) ELSE make_date(year,11,19) END WHERE af_d IS NULL;
\echo '== 키 수 / available_from 이동 (B=3.2만, C=+연장신고서 제외, D=+3.3 보강) =='
SELECT report_type, count(*) keys,
  count(*) FILTER (WHERE af_b <> af) b_moved, count(*) FILTER (WHERE af_b > af) b_later, count(*) FILTER (WHERE af_b < af) b_earlier,
  count(*) FILTER (WHERE af_c <> af_b) c_vs_b, count(*) FILTER (WHERE af_d <> af_c) d_vs_c,
  count(*) FILTER (WHERE af_d <> af) d_moved, count(*) FILTER (WHERE af_d > af) d_later, count(*) FILTER (WHERE af_d < af) d_earlier
FROM k_dates GROUP BY 1 ORDER BY 1;
\echo '== amendment_from (키) =='
SELECT report_type,
  count(*) FILTER (WHERE am IS NOT NULL) before_has,
  count(*) FILTER (WHERE am IS NULL AND am_b IS NOT NULL) b_new, count(*) FILTER (WHERE am IS NOT NULL AND am_b IS NULL) b_lost, count(*) FILTER (WHERE am IS NOT NULL AND am_b IS NOT NULL AND am<>am_b) b_changed,
  count(*) FILTER (WHERE am_d IS NOT NULL) d_has,
  count(*) FILTER (WHERE am IS NULL AND am_d IS NOT NULL) d_new, count(*) FILTER (WHERE am IS NOT NULL AND am_d IS NULL) d_lost, count(*) FILTER (WHERE am IS NOT NULL AND am_d IS NOT NULL AND am<>am_d) d_changed
FROM k_dates GROUP BY 1 ORDER BY 1;
\echo '== 성질: 12월 결산 키 available_from < 기간말 (fscl_month=12) =='
SELECT k.report_type, count(*) FILTER (WHERE af < pe) before_, count(*) FILTER (WHERE af_d < pe) after_
FROM (SELECT k.*, CASE report_type WHEN 'FY' THEN make_date(year,12,31) WHEN 'H1' THEN make_date(year,6,30) WHEN 'Q1' THEN make_date(year,3,31) ELSE make_date(year,9,30) END pe FROM k_dates k) k
JOIN stocks s USING (ticker) WHERE s.fscl_month = 12 GROUP BY 1 ORDER BY 1;
\echo '== 이동 폭 (D, 일) =='
SELECT report_type, width_bucket(abs(af_d - af), array[1,8,31,91,366,100000]) b, count(*) FROM k_dates WHERE af_d<>af GROUP BY 1,2 ORDER BY 1,2;
\echo '== §8-2 측정: 정정 2회 이상 키 (D) =='
SELECT d.report_type, count(*) FROM (SELECT ticker, year, report_type FROM disclosures WHERE is_amendment AND COALESCE(report_nm,'') NOT LIKE '%연장신고서%' GROUP BY 1,2,3 HAVING count(*)>=2) d JOIN (SELECT DISTINCT ticker,year,report_type FROM k_before) k USING (ticker,year,report_type) GROUP BY 1 ORDER BY 1;
