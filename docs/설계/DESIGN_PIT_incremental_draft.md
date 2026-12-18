# 재무 일상 증분 재작성 사유 `pit_incremental` 설계안 (초안)

> 2026-12-18 사용자 지시(PIT-A/B 3단계 결정 5): 설계안만. 구현은 재무·공시 크론 재개 전.
> 전제: `ingest/fin_rewrite.py` 의 `REWRITE_REASONS = {'pit_reclassify'}` (2026-12-17 승인). 새 사유 추가는 사용자 승인 필요.
> 라벨: `[검증된 사실]` / `[확실하지 않은 사실]` / `[Claude의 의견]`.

---

## 1. 요지

1.1. 문제
- `pit_loader.build_financials_pit`·`dq_gate.evaluate_all` 은 **전 키를 다시 쓴다** → 지금은 `pit_reclassify` 없이는 실행 불가 `[검증된 사실]`
- 크론 재개 후 매일 필요한 일은 "그날 새 공시가 닿는 기간 키"만 다시 만드는 것 → 전 키 재작성 사유를 매일 쓰면 가드가 장식이 된다

1.2. 제안
- 사유 `pit_incremental` 신설: **그 실행에서 새로 들어온 rcept_no 가 닿는 기간 키만** `financials_pit` 재빌드 + `universe_gate_pit` 재평가
- "그 밖 행 변경 0" 을 **실행 시점 검사**로 강제 (실행 전후 대조, 어기면 롤백·실패)

---

## 2. 대상 키 산출

2.1. 입력 = 실행 단위의 새 공시 집합 `R` (rcept_no)
- `dart_ingest._upsert_disclosures` 가 INSERT 된 rcept_no 를 반환하도록 확장 (ON CONFLICT 갱신분은 제외 — 기존 공시의 메타 변경은 증분이 아니다)
- 같은 실행에서 `financials` 에 새로 upsert 된 키(`_upsert_financials`)도 포함 — 값이 바뀐 키

2.2. 대상 키 `K` = `{(ticker, year, report_type) | rcept_no ∈ R}` ∪ 새 financials 키
- year·report_type 은 `disclosure_key_year`(보고서명 기간)로 산출 — 재분류 규칙과 같은 함수
- 연장신고서는 날짜 산출에서 빠지므로 `K` 에서도 뺀다

2.3. 게이트 재평가 범위 = `K` ∪ `K` 의 다음 FY 키
- 근거: `dq_gate.evaluate_ticker` 의 R05·P01·P02·P05 가 직전 FY 를 읽는다 → FY 키가 바뀌면 다음 해 FY 판정도 바뀔 수 있다

---

## 3. 실행 시점 검사

3.1. 인자
- `build_financials_pit(keys=K, *, rewrite_reason='pit_incremental')`, `evaluate_keys(keys=K', *, rewrite_reason='pit_incremental')`
- `pit_incremental` 이면 `keys` 필수(빈 집합 허용 = 아무 일도 안 함). `keys=None`(전 키)는 `pit_reclassify` 에서만 허용

3.2. 사전·사후 대조 (같은 트랜잭션 안)
- 실행 전: `K` 밖 행의 지문 = `md5(string_agg(행 전체, 정렬))` 또는 `count, sum(amount), sum(original_amount), sum(available_from - 기준일), count(amendment_from)` — `financials_pit`·`universe_gate_pit` 각각
- 실행 후: 같은 지문 재계산 → 다르면 `ROLLBACK` + 예외 (`DRIFT-INGEST-001: pit_incremental 이 대상 밖 행을 바꿨다`)
- 비용: 전 테이블 지문 2회 (130만 행, 수 초) `[확실하지 않은 사실 — 미측정]`. 부담되면 `K` 밖 무작위 표본 대신 전수 유지가 원칙

3.3. 기록
- 실행마다 `status/data_freshness.json` 에 `fin_incremental: {keys, rows_written, gate_keys, fingerprint_ok}`

---

## 4. 원본값(original_amount)과의 관계

- 신규 정정 공시가 들어오면 `amendment_checker.refetch_financials` 가 `original_amount` 를 보전하고 amount 를 갱신한다
- 이 경로의 `original_amount` 는 "재수집 직전 amount" 다 → 그 amount 가 이미 다른 정정을 반영했으면 원본이 아니다 `[확실하지 않은 사실 — 2026-12-17 미측정 항목]`
- `[Claude의 의견]` 증분에서는 정정 공시의 **직전 비정정 공시 XBRL**(수정 해석기, 검증 통과 계정만)을 원본으로 기록하는 편이 일관적이다 — `xbrl_historical_ingest.process_one(rcept_no=...)` 재사용. NULL 칸만 채우는 원칙은 유지

---

## 5. 테스트 (구현 시)

| 종류 | 내용 |
|---|---|
| oracle | `pit_incremental` 에 `keys=None` 거부, 기본값 없음, DB 접속 전 거부 |
| integration | 새 rcept 1건 → 그 키만 바뀜, 다른 키 지문 불변. 대상 밖 행을 일부러 바꾸는 가짜 구현이 검사에 걸리는지(음성 대조) |
| integration | FY 키 변경 → 다음 FY 게이트만 추가 재평가 |

---

## 6. 결정 필요

| 번호 | 항목 | 안 |
|---|---|---|
| 1 | 사유 이름·범위 | `pit_incremental` = 새 rcept_no 가 닿는 키(+다음 FY 게이트)만 |
| 2 | 지문 방식 | 전수 md5(권장) / 집계값 |
| 3 | 증분 원본값 출처 | 직전 비정정 공시 XBRL(권장) / 현행 amendment_checker(재수집 직전 amount) |
