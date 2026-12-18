\pset footer off
DROP TABLE IF EXISTS k_after;
CREATE TABLE k_after AS SELECT DISTINCT ticker, year, report_type, available_from af, amendment_from am, fallback_used fb FROM financials_pit;
\echo '== 5.4-1 키별 available_from 이동 (재빌드 결과 vs 변경 전) =='
SELECT b.report_type, count(*) keys, count(*) FILTER (WHERE a.af<>b.af) moved, count(*) FILTER (WHERE a.af>b.af) later, count(*) FILTER (WHERE a.af<b.af) earlier,
       count(*) FILTER (WHERE a.fb AND NOT b.fb) to_fallback, count(*) FILTER (WHERE b.fb AND NOT a.fb) from_fallback
FROM k_before b JOIN k_after a USING (ticker,year,report_type) GROUP BY 1 ORDER BY 1;
\echo '== 재빌드 결과 = SQL 시뮬레이션(D) 일치 확인 (불일치 키 수) =='
SELECT count(*) FILTER (WHERE a.af <> d.af_d) af_diff, count(*) FILTER (WHERE a.am IS DISTINCT FROM d.am_d) am_diff FROM k_after a JOIN k_dates d USING (ticker,year,report_type);
\echo '== 5.4-2 amendment_from (키) =='
SELECT b.report_type, count(*) FILTER (WHERE b.am IS NOT NULL) before_has, count(*) FILTER (WHERE a.am IS NOT NULL) after_has,
  count(*) FILTER (WHERE b.am IS NULL AND a.am IS NOT NULL) new_, count(*) FILTER (WHERE b.am IS NOT NULL AND a.am IS NULL) lost,
  count(*) FILTER (WHERE b.am IS NOT NULL AND a.am IS NOT NULL AND a.am<>b.am) changed
FROM k_before b JOIN k_after a USING (ticker,year,report_type) GROUP BY 1 ORDER BY 1;
\echo '== 5.4-3 original_amount (financials 행) =='
SELECT f.report_type, count(*) FILTER (WHERE b.original_amount IS NOT NULL) before_filled, count(*) FILTER (WHERE f.original_amount IS NOT NULL) after_filled,
  count(*) FILTER (WHERE b.original_amount IS NULL AND f.original_amount IS NOT NULL) newly_filled,
  count(*) FILTER (WHERE b.original_amount IS NOT NULL AND f.original_amount IS DISTINCT FROM b.original_amount) rewritten
FROM financials f JOIN b_fin_orig b USING (id) GROUP BY 1 ORDER BY 1;
SELECT mode, report_type, count(*) rows_, count(DISTINCT (ticker,year,report_type)) keys_, count(*) FILTER (WHERE reconciled) reconciled_rounding FROM original_amount_log GROUP BY 1,2 ORDER BY 1,2;
\echo '== 노출: 정정 있음 + 원본 미상(정정일 전 제외) 행·키 (financials_pit) =='
SELECT 'before' s, report_type, count(*) rows_, count(DISTINCT (ticker,year,report_type)) keys_ FROM b_financials_pit WHERE amendment_from IS NOT NULL AND original_amount IS NULL GROUP BY 1,2
UNION ALL SELECT 'after', report_type, count(*), count(DISTINCT (ticker,year,report_type)) FROM financials_pit WHERE amendment_from IS NOT NULL AND original_amount IS NULL GROUP BY 1,2 ORDER BY 2,1;
\echo '== 읽히는 원본≠정정 (financials_pit, amendment_from 있음) — 부록 B.2 표의 변경 후 =='
SELECT 'after' s, CASE WHEN original_amount=-amount THEN 'sign' WHEN abs(original_amount-amount)<1000 THEN 'round' ELSE 'other' END kind, report_type, count(*), count(DISTINCT (ticker,year,report_type))
FROM financials_pit WHERE amendment_from IS NOT NULL AND original_amount IS NOT NULL AND original_amount<>amount GROUP BY 1,2,3 ORDER BY 3,2;
\echo '== 5.4-4 게이트 (universe_gate_pit) =='
SELECT b.report_type, count(*) keys, count(*) FILTER (WHERE a.status<>b.status) status_chg, count(*) FILTER (WHERE b.status='REJECT' AND a.status='PASS') rej2pass, count(*) FILTER (WHERE b.status='PASS' AND a.status='REJECT') pass2rej,
  count(*) FILTER (WHERE a.status_amended IS DISTINCT FROM b.status_amended) st_am_chg,
  count(*) FILTER (WHERE a.amendment_from IS DISTINCT FROM b.amendment_from) am_chg,
  count(*) FILTER (WHERE a.amendment_from IS NOT NULL AND a.status<>a.status_amended) flips_after, count(*) FILTER (WHERE b.amendment_from IS NOT NULL AND b.status<>b.status_amended) flips_before
FROM b_universe_gate_pit b JOIN universe_gate_pit a USING (ticker,year,report_type) GROUP BY 1 ORDER BY 1;
