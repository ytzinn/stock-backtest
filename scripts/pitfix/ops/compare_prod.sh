#!/bin/bash
# 적용 후 운영 대 임시 DB 지문 대조 (읽기만).
SRC=$(cd "$(dirname "$0")/../../.." && pwd); W=${PITFIX_WORK:-$HOME/.ingest_work/pitfix_prod}
for F in fingerprint fingerprint_post; do
  docker exec -i stock-backtest-db-1 psql -U postgres -d backtest -At < $SRC/scripts/pitfix/sql/prod/$F.sql > $W/${F}_prod_after.txt
  docker exec -i pitfix_scratch psql -U postgres -d pitfix_scratch -At < $SRC/scripts/pitfix/sql/prod/$F.sql > $W/${F}_scratch_after.txt
  diff $W/${F}_prod_after.txt $W/${F}_scratch_after.txt && echo "MATCH $F" || echo "DIFF $F"
done
