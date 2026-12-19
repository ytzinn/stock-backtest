#!/bin/bash
# PIT-A/B 3단계 운영 적용. 반드시  flock -x -w <초> /tmp/backtest_ingest.lock  아래에서 실행한다.
# 순서 = 임시 DB 2단계와 같다: v14·v15 → B.3 대상 → §3.2 → §3.3 → B.3 판정·재추출 → §3.4(2샤드) → §3.5 → 확장 B.3 → §3.5
set -euo pipefail
SRC=$(cd "$(dirname "$0")/../../.." && pwd); cd "$SRC"
export PITFIX_TARGET=prod PITFIX_CONFIRM=backtest:5433 PITFIX_WORK=${PITFIX_WORK:-$HOME/.ingest_work/pitfix_prod}
W=$PITFIX_WORK; mkdir -p "$W"; PSQL="docker exec -i stock-backtest-db-1 psql -U postgres -d backtest -v ON_ERROR_STOP=1"
PY="/opt/stock-backtest/venv/bin/python -I $SRC/scripts/pitfix/run.py"
step() { echo "=== $(date -u +%FT%T) $*"; }
step "잠금 안에서 시작. commit=$(git rev-parse HEAD) dirty=$(git status --porcelain | wc -l)"
[ "$(git status --porcelain | wc -l)" = 0 ] || { echo "STOP: 작업 트리 변경 있음"; exit 10; }
flock -n -s /tmp/backtest_ingest.lock -c true && { echo "STOP: 배타 잠금 아래가 아님"; exit 10; } || true
if crontab -l | grep -v '^\s*#' | grep -E 'dart_ingest|pit_loader|dq_gate|amendment_checker|xbrl_historical'; then echo "STOP: 재무·공시 크론 활성"; exit 10; fi
step "재무·공시 크론 정지 확인 (활성 줄 0)"
$PSQL -At < scripts/pitfix/sql/prod/fingerprint.sql > "$W/fp_pre_lock.txt"
diff "$W/fp_pre_lock.txt" ~/backups/pre_pitfix_prod_20261219/fp_prod.txt || { echo "STOP: 백업 이후 운영 4개 테이블이 바뀜"; exit 11; }
step "잠금 안 지문 = 백업 지문"
$PSQL < ingest/migrations/v14_disclosure_periods.sql
$PSQL < ingest/migrations/v15_original_amount_log.sql
$PSQL < scripts/pitfix/sql/prod/audit_b2.sql
step "§3.2 재분류"
$PY scripts.pit_reclassify_disclosures --apply --confirm-db backtest:5433 --rewrite-reason pit_reclassify --json "$W/s32_changes.json"
step "§3.3 목록 대조"
$PY s33_listscan > "$W/s33.log" 2>&1 || { echo "STOP: s33 rc=$?"; tail -3 "$W/s33.log"; exit 12; }
grep -v " INFO " "$W/s33.log" | tail -2
step "부록 B.3 판정·재추출 (b2_rows)"
$PY b3_judge --apply --table=pitfix_audit.b2_rows > "$W/b3.log" 2>&1; grep -v " INFO " "$W/b3.log" | tail -2
grep -q "QUOTA 020" "$W/b3.log" && { echo "STOP: 020 in b3"; exit 13; } || true
step "§3.4 원본 복구 (2샤드)"
$PY s34_recover --shard=0/2 > "$W/s34_s0.log" 2>&1 & P0=$!
$PY s34_recover --shard=1/2 > "$W/s34_s1.log" 2>&1 & P1=$!
wait $P0; wait $P1
grep -h DONE "$W"/s34_s*.log; grep -q "QUOTA 020" "$W"/s34_s*.log && { echo "STOP: 020 in s34"; exit 13; } || true
step "§3.5 재빌드·게이트 (1차)"
$PY s35_run
$PSQL < scripts/pitfix/sql/prod/audit_b3x.sql
step "부록 B.3 확장 판정·재추출 (b3x_rows)"
$PY b3_judge --apply --table=pitfix_audit.b3x_rows > "$W/b3x.log" 2>&1; grep -v " INFO " "$W/b3x.log" | tail -2
grep -q "QUOTA 020" "$W/b3x.log" && { echo "STOP: 020 in b3x"; exit 13; } || true
step "§3.5 재빌드·게이트 (2차)"
$PY s35_run
step "적용 끝"
