\pset footer off
-- 공개일(available_from) 이동 키의 원인별 분해 (2026-12-18 사용자 지시). k_dates·k_before·b_disclosures 필요.
DROP TABLE IF EXISTS mv;
CREATE TABLE mv AS
WITH m AS (SELECT DISTINCT ticker, year, report_type, af, af_b, af_c, af_d FROM k_dates WHERE af_d <> af),
src AS (  -- 종전 af 를 만든 공시 (종전 분류 b_disclosures 기준, 같은 날 여러 건이면 아무거나 1건 — 사유는 같은 날 기준)
  SELECT DISTINCT ON (m.ticker, m.year, m.report_type) m.*, d.report_nm old_nm,
         (regexp_match(d.report_nm, '\((\d{4})\.(\d{2})\)'))[1]::int old_py,
         (regexp_match(d.report_nm, '\((\d{4})\.(\d{2})\)'))[2]::int old_pm
  FROM m LEFT JOIN b_disclosures d ON d.ticker=m.ticker AND d.year=m.year AND d.report_type=m.report_type AND d.rcept_dt=m.af
  ORDER BY m.ticker, m.year, m.report_type, (COALESCE(d.report_nm,'') LIKE '%연장신고서%') DESC, (d.report_nm ~ '^\[') DESC)
SELECT s.*, st.fscl_month,
  CASE WHEN af_c <> af_b THEN '연장신고서 제외'
       WHEN af_d <> af_c THEN '목록 보강(§3.3)'
       WHEN af_b < af THEN '재분류: 제 기간 원 공시가 다른 키에 있다 들어옴(빨라짐)'
       WHEN old_py IS NULL THEN '재분류: 기간 표기 없음'
       WHEN old_py <> year AND old_nm ~ '^\[(기재|첨부)정정\]' THEN '재분류: 다른 기간 정정 공시가 빠짐'
       WHEN old_py <> year THEN '재분류: 다른 기간 원 공시가 빠짐'
       ELSE '재분류: 기타' END cause,
  (st.fscl_month IS DISTINCT FROM 12 OR EXISTS (SELECT 1 FROM disclosures d JOIN disclosure_periods p USING (rcept_no)
     WHERE d.ticker=s.ticker AND d.report_type='FY' AND p.period_month<>12 AND COALESCE(d.report_nm,'') NOT LIKE '%연장신고서%')) non12
FROM src s LEFT JOIN stocks st USING (ticker);
\echo '== 원인 × 보고서 (키) =='
SELECT cause, count(*) FILTER (WHERE report_type='FY') fy, count(*) FILTER (WHERE report_type='H1') h1,
       count(*) FILTER (WHERE report_type='Q1') q1, count(*) FILTER (WHERE report_type='Q3') q3, count(*) total,
       count(*) FILTER (WHERE non12) non12_company
FROM mv GROUP BY 1 ORDER BY total DESC;
\echo '== 진단 정의(12월 결산 FY·H1, 종전 af < 기간말) 대비 =='
SELECT report_type,
  count(*) FILTER (WHERE af < CASE report_type WHEN 'FY' THEN make_date(year,12,31) ELSE make_date(year,6,30) END AND fscl_month=12) diag_def,
  count(*) FILTER (WHERE NOT (af < CASE report_type WHEN 'FY' THEN make_date(year,12,31) ELSE make_date(year,6,30) END) AND fscl_month=12) after_period_end,
  count(*) FILTER (WHERE fscl_month IS DISTINCT FROM 12) non12_or_null
FROM mv WHERE report_type IN ('FY','H1') GROUP BY 1 ORDER BY 1;
\echo '== 참고: 재빌드로 새로 생긴 키 (이동 아님) =='
SELECT a.report_type, count(*) FROM (SELECT DISTINCT ticker,year,report_type FROM financials_pit) a
LEFT JOIN (SELECT DISTINCT ticker,year,report_type FROM b_financials_pit) b USING (ticker,year,report_type) WHERE b.ticker IS NULL GROUP BY 1;
