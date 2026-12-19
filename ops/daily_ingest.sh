#!/bin/bash
# 일별 수집 묶음 (2026-12-17 사용자 승인): 종목 마스터(추가만) → 가격(KRX 공식) → 시총 → 상장폐지 → data_freshness(그날 가격 결측 검사 포함).
# 재무·공시 수집은 PIT-A/B 설계서 처리 전까지 정지 — 여기에 넣지 않는다.
#
# 잠금: flock -x /tmp/backtest_ingest.lock (묶음 전체 하나). 연구 실행은 flock -s 로 같은 파일을 잡는다.
#       3시간 기다려도 못 잡으면 실패 알림. 프로세스가 죽으면 잠금은 자동 해제.
# end:  직전 XKRX 거래일(KST) 을 한 번 계산해 가격 수집에 명시한다.
# 알림: ingest.alerts (portfolio 텔레그램 봇을 별도 프로세스로 호출, 머리말 "[backtest]" 하나). 아무 일 없는 성공은 조용히.
# 일정 (2026-12-19 사용자 승인): 거래일 다음 날 09:30 KST 시작, 화~토. 이미 수집된 end 면 조용히 종료,
#       end 자료 미게시(0행·timeout)면 30분마다 재시도, 12:00 KST 를 넘기면 실패 알림.
#       서버 cron 은 UTC 고정이고 CRON_TZ 미지원(Debian cron 3.0pl1) → crontab 은 UTC 00:30 으로 적는다.
set -uo pipefail

ROOT=/opt/stock-backtest
PY=$ROOT/venv/bin/python
LOG=$ROOT/logs/daily_ingest.log
LOCK=/tmp/backtest_ingest.lock
STATE=$(mktemp /tmp/backtest_freshness.XXXXXX)
export PYTHONPATH=$ROOT
cd "$ROOT" || exit 1
exec >>"$LOG" 2>&1

# 알림은 모두 ingest.alerts 로 (문구·머리말·전송 한곳, 2026-12-19). 여기서 문구를 만들지 않는다.
fail() {   # fail <kind> [--end .. --attempts .. --detail .. --until .. --lock .. --errors ..]
    local kind=$1; shift
    $PY -m ingest.alerts fail --kind "$kind" "$@" || echo "$(date -Is) 알림 전송 실패 (kind=$kind)"
}

echo "=== $(date -Is) 시작 (pid $$)"

END=$($PY -c 'from ingest.calendar_kr import previous_session; from ingest.krx_ohlcv import today_kst; print(previous_session(today_kst()).strftime("%Y%m%d"))') \
    || { fail calendar; rm -f "$STATE"; exit 1; }
echo "$(date -Is) end=$END"

# 이미 수집된 거래일이면 조용히 종료 (월요일 휴장 뒤 화요일 등). 오류가 남은 실행은 수집됨으로 보지 않는다.
if $PY -m ingest.krx_ready done --end "$END"; then
    echo "$(date -Is) 이미 수집된 거래일 ($END) — 종료"
    rm -f "$STATE"
    exit 0
fi

# 게시 대기 (2026-12-19 사용자 승인): end 자료가 0행·timeout 이면 30분마다 재시도, RETRY_UNTIL(KST, 기본 12:00)
# 을 넘기면 실패 알림. 시도 시각은 시작 시각 + k×30분으로 고정(조회 소요로 밀리지 않게). 대기 중에는 잠금을 잡지 않는다.
RETRY_UNTIL=${RETRY_UNTIL:-12:00}
INTERVAL=${RETRY_INTERVAL:-1800}
DEADLINE=$(TZ=Asia/Seoul date -d "today $RETRY_UNTIL" +%s)
T0=$(date +%s)
N=0
while :; do
    N=$((N + 1))
    RES=$($PY -m ingest.krx_ready probe --end "$END"); RC=$?
    echo "$(date -Is) 게시 확인 시도 $N: $RES (rc=$RC)"
    [ $RC -eq 0 ] && break
    if [ $RC -ne 3 ]; then
        fail probe_error --end "$END" --attempts "$N" --detail "$RES"
        rm -f "$STATE"; exit 1
    fi
    NEXT=$((T0 + N * INTERVAL))
    if [ "$NEXT" -gt "$DEADLINE" ]; then
        fail not_ready --end "$END" --until "$RETRY_UNTIL" --attempts "$N" --detail "$RES"
        rm -f "$STATE"; exit 1
    fi
    W=$((NEXT - $(date +%s)))
    [ "$W" -gt 0 ] && sleep "$W"
done
echo "$(date -Is) KRX $END 게시 확인 — 시도 ${N}회"

exec 9>"$LOCK"
if ! flock -x -w 10800 9; then
    echo "$(date -Is) 잠금 3시간 대기 실패"
    fail lock_timeout --lock "$LOCK"
    rm -f "$STATE"; exit 1
fi
echo "$(date -Is) 잠금 획득"

ERRS=()
$PY -m ingest.data_freshness before --state "$STATE" || ERRS+=("freshness-before")
$PY -m ingest.stock_master_ingest --end "$END"     || ERRS+=("stock_master_ingest")
$PY -m ingest.price_ingest --end "$END"            || ERRS+=("price_ingest")
$PY -m ingest.market_cap_ingest                    || ERRS+=("market_cap_ingest")
$PY -m ingest.delisting_ingest --universe-only     || ERRS+=("delisting_ingest")

ARGS=()
for e in "${ERRS[@]+"${ERRS[@]}"}"; do ARGS+=(--error "$e"); done
if MSG=$($PY -m ingest.data_freshness after --state "$STATE" --end "$END" "${ARGS[@]+"${ARGS[@]}"}"); then
    if [ -n "$MSG" ]; then
        echo "$MSG"
        printf '%s\n' "$MSG" | $PY -m ingest.alerts summary || echo "$(date -Is) 알림 전송 실패 (summary)"
    fi
else
    ERRS+=("freshness-after")
    fail status_failed --errors "${ERRS[*]}"
fi
rm -f "$STATE"
echo "=== $(date -Is) 끝 (오류 ${#ERRS[@]}건)"
[ ${#ERRS[@]} -eq 0 ]
