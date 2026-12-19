#!/bin/bash
# PIT-A/B 3단계 되돌리기 — 사용자 승인 후에만. 반드시  flock -x -w 7200 /tmp/backtest_ingest.lock  아래에서 실행.
# 1) 이번 적용이 새로 만든 것 삭제(disclosure_periods 가 disclosures 를 참조하므로 먼저) 2) 백업 4개 테이블 복원 3) 지문 = 백업 지문 확인
set -euo pipefail
SRC=$(cd "$(dirname "$0")/../../.." && pwd); D=~/backups/pre_pitfix_prod_20261219
sha256sum -c "$D/SHA256SUMS"
flock -n -s /tmp/backtest_ingest.lock -c true && { echo "STOP: 배타 잠금 아래가 아님"; exit 10; } || true
PSQL="docker exec -i stock-backtest-db-1 psql -U postgres -d backtest -v ON_ERROR_STOP=1"
$PSQL -c "DROP TABLE IF EXISTS disclosure_periods, original_amount_log; DROP SCHEMA IF EXISTS pitfix_audit CASCADE"
docker exec -i stock-backtest-db-1 pg_restore -U postgres -d backtest --clean --if-exists --single-transaction < "$D/pit_tables.dump"
$PSQL -At < "$SRC/scripts/pitfix/sql/prod/fingerprint.sql" > "$D/fp_after_restore.txt"
diff "$D/fp_after_restore.txt" "$D/fp_prod.txt" && echo "RESTORED: 지문 = 백업 지문" || { echo "RESTORE DIFF"; exit 20; }
