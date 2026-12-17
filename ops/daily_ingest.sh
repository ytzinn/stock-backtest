#!/bin/bash
# 일별 수집 묶음 (2026-12-17 사용자 승인): 종목 마스터(추가만) → 가격(KRX 공식) → 시총 → 상장폐지 → data_freshness(그날 가격 결측 검사 포함).
# 재무·공시 수집은 PIT-A/B 설계서 처리 전까지 정지 — 여기에 넣지 않는다.
#
# 잠금: flock -x /tmp/backtest_ingest.lock (묶음 전체 하나). 연구 실행은 flock -s 로 같은 파일을 잡는다.
#       3시간 기다려도 못 잡으면 실패 알림. 프로세스가 죽으면 잠금은 자동 해제.
# end:  직전 XKRX 거래일(KST) 을 한 번 계산해 가격 수집에 명시한다.
# 알림: portfolio 의 텔레그램 봇(src/report/notify.py send) 을 별도 프로세스로 호출. 성공은 조용히.
set -uo pipefail

ROOT=/opt/stock-backtest
PY=$ROOT/venv/bin/python
LOG=$ROOT/logs/daily_ingest.log
LOCK=/tmp/backtest_ingest.lock
STATE=$(mktemp /tmp/backtest_freshness.XXXXXX)
export PYTHONPATH=$ROOT
cd "$ROOT" || exit 1
exec >>"$LOG" 2>&1

notify() {
    ( cd "$HOME/portfolio" && .venv/bin/python - "[backtest] $1" <<'EOF'
import sys
sys.path.insert(0, 'src')
from report.notify import send
raise SystemExit(0 if send(sys.argv[1]) else 1)
EOF
    ) || echo "$(date -Is) 알림 전송 실패: $1"
}

echo "=== $(date -Is) 시작 (pid $$)"
exec 9>"$LOCK"
if ! flock -x -w 10800 9; then
    echo "$(date -Is) 잠금 3시간 대기 실패"
    notify "수집 실패: 잠금(${LOCK}) 3시간 대기 초과 — 연구 실행이 잡고 있을 수 있음"
    exit 1
fi
echo "$(date -Is) 잠금 획득"

END=$($PY -c 'from ingest.calendar_kr import previous_session; from ingest.krx_ohlcv import today_kst; print(previous_session(today_kst()).strftime("%Y%m%d"))') \
    || { notify "수집 실패: 거래일 달력 계산 오류"; exit 1; }
echo "$(date -Is) end=$END"

ERRS=()
$PY -m ingest.data_freshness before --state "$STATE" || ERRS+=("freshness-before")
$PY -m ingest.stock_master_ingest --end "$END"     || ERRS+=("stock_master_ingest")
$PY -m ingest.price_ingest --end "$END"            || ERRS+=("price_ingest")
$PY -m ingest.market_cap_ingest                    || ERRS+=("market_cap_ingest")
$PY -m ingest.delisting_ingest --universe-only     || ERRS+=("delisting_ingest")

ARGS=()
for e in "${ERRS[@]+"${ERRS[@]}"}"; do ARGS+=(--error "$e"); done
MSG=$($PY -m ingest.data_freshness after --state "$STATE" --end "$END" "${ARGS[@]+"${ARGS[@]}"}") \
    || MSG="수집 상태 기록 실패 (data_freshness after). 단계 오류: ${ERRS[*]:-없음}"
rm -f "$STATE"

if [ -n "$MSG" ]; then
    echo "$MSG"
    notify "$(echo "$MSG" | head -c 900)"
fi
echo "=== $(date -Is) 끝 (오류 ${#ERRS[@]}건)"
[ ${#ERRS[@]} -eq 0 ]
