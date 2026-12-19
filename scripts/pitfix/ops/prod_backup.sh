#!/bin/bash
# 3단계 직전 운영 4개 테이블 재백업 + 임시 인스턴스(pitfix_scratch 컨테이너의 별도 DB) 복원 검증.
# 추가 검증: 2026-12-17 백업(임시 DB 2단계의 출발점)도 복원해 지문이 운영 현재와 같은지 본다.
set -euo pipefail
SRC=$(cd "$(dirname "$0")/../../.." && pwd)
D=~/backups/pre_pitfix_prod_20261219; mkdir -p "$D"; cd "$D"
P=stock-backtest-db-1; S=pitfix_scratch; FP=$SRC/scripts/pitfix/sql/prod/fingerprint.sql
echo "start $(date -u +%FT%T)"
docker exec $P pg_dump -U postgres -Fc -t disclosures -t financials -t financials_pit -t universe_gate_pit backtest > pit_tables.dump
docker exec $P pg_dump -U postgres -Fc -t stocks backtest > stocks_aux.dump
sha256sum pit_tables.dump stocks_aux.dump > SHA256SUMS; cat SHA256SUMS; ls -l
docker exec -i $P psql -U postgres -d backtest -At < $FP > fp_prod.txt
for DB in prodpre_20261219 pre17_20261217; do
  docker exec $S dropdb -U postgres --if-exists $DB; docker exec $S createdb -U postgres $DB
  docker exec -i $S pg_restore -U postgres -d $DB --no-owner < stocks_aux.dump
done
docker exec -i $S pg_restore -U postgres -d prodpre_20261219 --no-owner < pit_tables.dump
docker exec -i $S pg_restore -U postgres -d pre17_20261217 --no-owner < ~/backups/pre_pitfix_20261217/pit_tables.dump
docker exec -i $S psql -U postgres -d prodpre_20261219 -At < $FP > fp_restored.txt
docker exec -i $S psql -U postgres -d pre17_20261217 -At < $FP > fp_pre17.txt
ok=1
diff fp_prod.txt fp_restored.txt >/dev/null && echo "RESTORE MATCH (4 tables)" || { echo "RESTORE DIFF"; diff fp_prod.txt fp_restored.txt; ok=0; }
diff fp_prod.txt fp_pre17.txt >/dev/null && echo "PROD_NOW == 2026-12-17 BACKUP (임시 DB 출발점과 같은 상태)" || { echo "PROD_NOW != 12-17 BACKUP"; diff fp_prod.txt fp_pre17.txt; ok=0; }
for T in disclosures financials financials_pit universe_gate_pit; do
  B=$(docker exec -i $S psql -U postgres -d prodpre_20261219 -At -q -c "begin" -c "delete from $T where ctid=(select ctid from $T limit 1)" -f /dev/stdin -c "rollback" < $FP | md5sum)
  A=$(md5sum < fp_prod.txt)
  [ "$A" != "$B" ] && echo "NEG-CONTROL OK $T" || { echo "NEG-CONTROL FAILED $T"; ok=0; }
done
docker exec -i $S psql -U postgres -d prodpre_20261219 -At < $FP | diff -q - fp_prod.txt >/dev/null && echo "POST-ROLLBACK MATCH" || { echo "POST-ROLLBACK DIFF"; ok=0; }
echo "ALL_OK=$ok end $(date -u +%FT%T)"
