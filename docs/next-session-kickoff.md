# 다음 세션 시작점 (2026-12-17 작성)

> 근거 기록: `DECISIONS.md` 2026-12-17 절, `experiments/runs/2026.12.17._KRX_PRICE_SWITCH.md`.
> 서버 접속·스크립트 규칙은 CLAUDE.md (서버 스크립트는 `python -I`, 작업 디렉터리 `~/.ingest_work`).

---

## 1. 세션 1 — 일별 수집 크론 설치 → **2026-12-19 완료** (재시도 방식, DECISIONS.md 2026-12-19 절)

> `[정정 2026-12-19]` 아래 1.1~1.3 은 12/17 작성 당시 계획이다. probe 결과로 고정 시각을 정할 수 없어 재시도 방식으로 바꿔 설치했다:
> `30 0 * * 2-6` UTC(= 화~토 09:30 KST), 미게시면 30분마다 재시도, 12:00 KST 초과 시 실패 알림. 남은 확인은 1.4 중
> 이력 끊김 분기(대상이 생길 때)와 의도적 실패 1회뿐이다. 신규 보류 021040·021045(12/17, after_suspension) 처리 판단 필요.

1.1. 현재 상태 (12/17 기준, 지난 내용)
- 서버 crontab 의 가격·시총·상장폐지·상태점검 4줄은 `#PAUSED-20261106` 주석 그대로. 재무·공시 수집은 넣지 않는다(정지 유지)
- 데이터 끝: price_history·market_cap_history·krx_daily_snapshot·krx_daily_ohlcv 2026-12-16
- 수집 묶음 `ops/daily_ingest.sh`: 종목 마스터(추가만) → 가격(KRX 공식) → 시총 → 상장폐지 → data_freshness
    - `flock -x /tmp/backtest_ingest.lock` (대기 상한 3시간), end = 직전 XKRX 거래일 자동 계산
    - 로그 `/opt/stock-backtest/logs/daily_ingest.log`, 상태 `/opt/stock-backtest/status/data_freshness.json`
    - 알림: portfolio 텔레그램 봇(`~/portfolio/.venv` 로 `src/report/notify.py send` 호출), 머리말 `[backtest]`

1.2. 수집 시각 정하기
- 게시 시각 시험 결과: 서버 `~/.ingest_work/krx_probe.jsonl` (줄마다 `probe_at_kst`, `basDd=20261217`, 시장별 `rows`)
    - 12/17 18:58·21:00 KST = 0행 → 당일 저녁 수집 불가
    - 남은 시험: 23:00(12/17) · 07:00 · 08:00 · 08:30(12/18) KST
- 판정: 12/17자 `rows > 0` 이 처음 나온 시각 + 여유 30분 이상을 크론 시각으로. 전부 0행이면 설치하지 말고 보고

1.3. 설치
- `crontab -l > ~/backups/crontab_before_resume_20261218.txt` 후 편집
- `#PAUSED-20261106` 가격·시총·상장폐지 3줄은 **되살리지 말고 지운다** (옛 경로: pykrx 증분·19:00 KST·잠금 없음) → 한 줄로 교체
    - 예 (08:30 KST = 23:30 UTC 전날, 매일 — 휴장일은 달력이 건너뛰고 멱등이라 매일 돌려도 무방):
      `30 23 * * * /opt/stock-backtest/ops/daily_ingest.sh`
- `dashboard.health` 30분 줄은 계속 주석 (별도 결정 전까지)
- DECISIONS.md 에 시각·근거(probe 결과) 기록

1.4. 첫 자동 실행 뒤 확인할 것
- `logs/daily_ingest.log`: 시작·잠금 획득·end·각 단계 종료, `오류 0건`
- `status/data_freshness.json`
    - `price_lag_sessions = 0`, `price_gaps_end = []`, `errors = []`
    - `tables.*.past_rows_rewritten` — 0 이 아니면 수정 이벤트(`price_tickers_rescaled`)와 대조
    - `price_holds.tickers` = 038060·099520 두 개(E 보류)만
- **이력 끊김 종목 처리**(`price_ingest.apply_day` 꼬리 결측 분기)가 실제로 도는지: 로그의 `꼬리 결측 … 채움` 또는 `보류` 줄.
  끊긴 종목이 없으면 이 분기는 실행되지 않는다 — 그 경우 "미실행(대상 없음)"으로 기록
- **결측 알림**: 결측이 있을 때만 텔레그램 `[backtest] 수집 실패: 가격 결측 …`. 성공만 있는 날은 알림 없음이 정상
- 의도적 실패 1회로 알림 경로 확인 (세션 B 과제 1.4): 예) 존재하지 않는 거래일을 end 로 단건 실행 → 알림 수신 확인

1.5. 열린 항목 (이 세션에서 다룰지 판단)
- 보류 E 2개 사: 038060 루멘스(이벤트 2개 중 하나 공시 불일치), 099520 DGI(공시 없는데 기존 이력은 반영) — 11/06 이후 가격 없음
- 2027 KRX 휴장일: 공지 원문 확인 후 `ingest/calendar_kr.EXTRA_HOLIDAYS` (제3자 자료상 2027-07-19 등). CLAUDE.md 달력 절 연 1회 절차

---

## 2. 세션 2 — 재무 수정 (PIT-A·PIT-B)

2.1. 입력
- 설계서 `docs/설계/DESIGN_PIT_AB_fix_v1.md` (v1 잠금 — 본문 수정 금지, 바꿀 것은 v2 로)
    - §8 결정 확정, §9 결정용 측정, 부록 A(비12월 키 제외 민감도, `[첨부추가]`=FALSE 확정), 부록 B(XBRL 해석기 오류)
- 진단 `docs/설계/DIAG_PIT_FYH1_report.md`, 이슈 `docs/open_issues.yaml` 의 PIT-A·PIT-B·PIT-REISSUE
- 재무 쪽 재작성 경로: `REWRITE_REASONS = {'pit_reclassify'}` 신설 + 실행 시점 검사 (승인됨, 아직 미구현)

2.2. 이번 세션 범위 = 설계서 §6 0~2단계
- **0단계 백업**: `disclosures`·`financials`·`financials_pit`·`universe_gate_pit` 덤프 → 별도 DB 복원 검증(행수·합계·음성 대조)
- **1단계 코드·테스트** (브랜치 `fix/pit-ab`)
    - §3.1 공시 분류: 4개 보고서 모두 보고서명 `(YYYY.MM)` 기간, `is_amendment` = `[기재정정]`·`[첨부정정]` (`[첨부추가]` 는 FALSE)
    - §3.2 기존 공시 재분류 스크립트(`--dry-run` 기본), §3.5 pit_loader `source_rcept_no` 정렬
    - **부록 B 1~2 먼저**: `xbrl_mapper._resolve_period` 수정(시작일·종료일·instant), 자본변동표 요소 배제, `decimals` 기록 →
      oracle 테스트(진단 3사례 + 12/17 6건: 007340 H1 2026, 377740 Q3 2025, 035200 H1 2023, 014680 Q1 2025, 128940 Q3 2022, 029480 H1 2026)
    - §3.4 선행 조건: 정정 없는 키에서 해석기 일치율 99% 이상 확인 전에는 원본값 복구 금지
    - fast + integration(5434) 통과, 특성화 테스트는 깨져도 자동 갱신 금지
- **2단계 섀도우(5436) 적용 → 대조표**(§5.4): available_from 이동 수, 새 amendment_from 수, original_amount 복구·실패 수,
  진단 §4-3 PBR 분모 5건 양성 대조
- 3단계(운영 적용) 이후는 사용자 승인 뒤

2.3. 주의
- 재무·공시 크론은 이 작업이 끝날 때까지 정지
- 예상 DART 호출: 1단계 약 1.3만~1.6만 회 (§7). 020 이면 즉시 중단·재개
- 부록 B: 기타 차이 1,035행(자본총계 378행 = PBR 분모 우선)은 원 공시 문서 표본 대조로 '진짜 정정' 대 '해석 오류' 판정 후 재추출
- 재발행(§6 5단계)은 가격 원천 전환·시총 `krx_pit` 재구축(2026-07-20~09-07)과 같은 기준선에서 1회, 부록 A 민감도 포함

---

## 3. 서버에 남은 일회성 타이머 (krx_probe, 2026-12-17 생성)

| 유닛 | 실행 시각 (UTC) | KST | 끝나면 |
|---|---|---|---|
| `krxprobe-12171400` | 2026-12-17 14:00 | 12/17 23:00 | 1회 실행 후 소멸 |
| `krxprobe-12172200` | 2026-12-17 22:00 | 12/18 07:00 | 〃 |
| `krxprobe-12172300` | 2026-12-17 23:00 | 12/18 08:00 | 〃 |
| `krxprobe-12172330` | 2026-12-17 23:30 | 12/18 08:30 | 〃 (마지막) |

- 모두 `systemd-run --user --on-calendar` 일회성 타이머, 읽기 전용(KRX API 조회 → `~/.ingest_work/krx_probe.jsonl` 추가)
- 마지막 실행 = 2026-12-18 08:30 KST. 확인: `systemctl --user list-timers --all | grep krxprobe` (실행 후에는 목록에서 사라진다)
