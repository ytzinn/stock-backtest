-- 운영·임시 DB 공통 지문 (적용 전 검증·적용 후 대조). evaluated_at·id·written_at 는 제외.
\pset footer off
\pset tuples_only on
SELECT 'disclosures', count(*), count(DISTINCT ticker), min(rcept_dt), max(rcept_dt), count(*) FILTER (WHERE is_amendment), sum(COALESCE(year,0)),
       md5(string_agg(rcept_no||':'||COALESCE(year::text,'')||':'||COALESCE(report_type,'')||':'||COALESCE(is_amendment::text,''), ',' ORDER BY rcept_no)) FROM disclosures;
SELECT 'financials', count(*), count(DISTINCT ticker), sum(amount), sum(original_amount), count(original_amount), sum(frmtrm_amount),
       md5(string_agg(ticker||year||report_type||fs_div||account_nm||':'||COALESCE(original_amount::text,''), ',' ORDER BY ticker,year,report_type,fs_div,account_nm)) FROM financials;
SELECT 'financials_pit', count(*), count(DISTINCT ticker), sum(amount), sum(original_amount), count(amendment_from), min(available_from), max(available_from),
       sum(available_from - date '2000-01-01'), count(*) FILTER (WHERE fallback_used),
       md5(string_agg(ticker||year||report_type||fs_div||account_nm||':'||available_from||':'||COALESCE(amendment_from::text,'')||':'||COALESCE(original_amount::text,'')||':'||COALESCE(source_rcept_no,''), ',' ORDER BY ticker,year,report_type,fs_div,account_nm)) FROM financials_pit;
SELECT 'universe_gate_pit', count(*), count(*) FILTER (WHERE status='PASS'), count(*) FILTER (WHERE status_amended='PASS'), count(amendment_from),
       md5(string_agg(ticker||year||report_type||status||':'||COALESCE(status_amended,'')||':'||COALESCE(amendment_from::text,'')||':'||reject_reasons::text||':'||flags::text, ',' ORDER BY ticker,year,report_type)) FROM universe_gate_pit;
