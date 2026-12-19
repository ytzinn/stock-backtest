\pset footer off
\pset tuples_only on
SELECT 'disclosure_periods', count(*), md5(string_agg(rcept_no||':'||COALESCE(period_year::text,'')||':'||COALESCE(period_month::text,'')||':'||parsed_from, ',' ORDER BY rcept_no)) FROM disclosure_periods;
SELECT 'original_amount_log', mode, report_type, count(*), sum(after_value), count(*) FILTER (WHERE reconciled) FROM original_amount_log GROUP BY 2,3 ORDER BY 2,3;
