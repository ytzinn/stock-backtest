# 결정·변경 기록

날짜 | 구분 | 내용

## 2026-12-17 — 데이터 갱신 재개 작업 (세션 A, 중간 상태)

- 2026-12-17 | 사용자 승인 | **2026-12-17 사용자 승인, 시총 폴백 구간 PIT 재구축.**
  `market_cap_ingest --rebuild-from-snapshot --from 20260911` 실행.
  2026-09-11 이후 행: `fdr_shares` 94,995행 → `krx_pit` 179,855행
  (신규 84,860행, 시총 값 변경 72,040행 / 2,406종목, 주식수 변경 0건).
  이 구간에 걸린 기존 백테스트 결과는 없음 (`backtest_runs.data_cutoff_date` 최대 2026-07-28).
  2026-09-07 이전의 `fdr_shares` 행은 승인 범위 밖이라 그대로 둠.
- 2026-12-17 | 백필 | `krx_daily_snapshot` 2026-09-11 ~ 12-16, 65거래일 (XKRX 세션과 일치).
- 2026-12-17 | 보존 | 변경 전 DB 덤프를 서버 `~/backups/irrecoverable_pre_20261217/` 에 보관 (sha256 동봉, 복원 검증은 안 함).
- 2026-12-17 | 확인 | 수집 크론 중지(`#PAUSED-20261106`)의 이유: Project-Management `WORKLOG.md` 2026-11-08
  "사용자 요청으로 자동 작업을 멈췄다". 감사·소스 차단·DB 손상 기록은 없음.
- 2026-12-17 | 보류 | 크론 재개, 가격·상장폐지·재무·공시 백필. 아래 결함에 대한 결정이 필요.
  1. 2026-09-14 부터 pykrx 일별 종가가 KRX 공식 종가와 약 83% 종목에서 다름
     (2026-09-11 까지는 약 1%). `price_history` 09-14~11-05 구간이 해당.
     09-15 이후 가격 크론은 매일 1,600~1,900종목의 전체 이력을 재작성했음.
  2. `dart_ingest._upsert_disclosures` 가 `disclosures.is_amendment` 를 채우지 않음
     (v8 마이그레이션 이후 적재된 정정공시가 미표시).
  3. `delisting_ingest` 가 상장일 `NaT` 삽입 오류로 실패.
  4. 19:30 KST 시총 수집은 당일 KRX 스냅샷이 아직 없어 FDR 폴백으로 기록하고 다시 받지 않음.

## 2026-12-17 — 세션 A 후속 (사용자 지시 [0]~[5])

- 2026-12-17 | 사용자 승인 | 보고의 "is_amendment 미기록"을 PIT-A/PIT-B 와 같은 문제로 본다.
  `dart_ingest.py` 수정, 기존 `disclosures.is_amendment` UPDATE, 재무·공시 백필은 **보류**.
  수정 설계서 초안 `docs/설계/DESIGN_PIT_AB_fix_draft.md` 승인 뒤 코드 수정.
- 2026-12-17 | 사용자 승인 | `diag/pit-fy-h1` origin push, 진단 문서를 master 병합(`de82456`, 문서만).
  `open_issues.yaml` 에 `PIT-REISSUE`(SPEC_15 결론·CANONICAL 성적 재발행 전 보류) 등재 후
  `make_canonical.py` 재생성(`93a1f99`).
- 2026-12-17 | 사용자 승인 | `delisting_ingest` NaT 처리 단독 커밋(`987efac`), 서버 배포 후 1회 실행:
  신규 상폐 59건 적재, 상장일 결측 36건 중 `stocks.listed_date` 로 10건 채움·26건 NULL.
  재실행 신규 0(멱등). `'listed'` 이벤트 2,770행은 전부 `listed_date` NULL 이라 이벤트로는 채운 건 0.
  이벤트 `listed_date` NULL 은 시점별 유니버스에 영향 없음 — 유니버스·상폐 판정은
  `delisted_date` 만 읽고, 상장기간은 `stocks.listed_date` → 가격이력 프록시(CORR-HARD-001).
- 2026-12-17 | 사용자 승인 | 수집 시각 이동: 12/18 07:00·08:00·08:30 KST 에 12/17자 KRX 스냅샷
  조회 시험(읽기만, systemd 사용자 타이머 `krxprobe-*`, 결과 `~/.ingest_work/krx_probe.jsonl`) 후 확정.
  모든 수집은 end = 직전 거래일 명시. 18:58 KST 시점 12/17자는 0행.
- 2026-12-17 | 사용자 승인 | 텔레그램은 portfolio `src/report/notify.py` 의 봇. `.env` 는 열지 않음.
- 2026-12-17 | 사용자 승인 | 크론 재개는 가격 원천 결정 뒤 가격·시총·상장폐지만. 재무·공시 수집은
  설계서 처리 끝까지 정지 유지. 가격 쓰기·백필은 원천 비교 보고 전까지 금지.
- 2026-12-17 | 사용자 승인 | 연구 경로(2번)는 별도 세션. R6 재현 cutoff 2026-11-05, 새 연구 기본
  cutoff 2026-09-11. 재무를 쓰는 결과에는 "PIT-A/B 미수정 데이터" 경고를 run_meta·summary 맨 위에.
- 2026-12-17 | 확인 | 가격 원천 비교(읽기만): KRX Open API 종가는 정규장 공식 종가(다음 날 기준가와
  100% 일치, 시총 = 종가 × 주식수 100%). 2026-09-14 부터 네이버(pykrx `adjusted=True`)·키움 ka10081
  종가가 KRX 와 다르고 둘끼리는 같음. 9/15 이후 재작성된 9/11 이전 가격은 KRX 와 100% 일치(오염 없음).
- 2026-12-17 | 확인 | dryrun 매니페스트(신호 2026-08-10) 시총을 KRX 스냅샷 값으로 바꿔도 선정 불변.
  다만 선정 13종목 중 2종목(203690 7/8 상폐, 008500 6/30 상폐)이 신호일 전 상폐 종목 — 2026-05~08
  상폐 피드 정지(CLAUDE.md 기록)와 같은 사고.

## 2026-12-17 — 가격 원천 전환·설계서 확정 (사용자 지시 [A]·[B])

- 2026-12-17 | 사용자 승인 | **규칙 조정**: "과거 행 재작성은 기존 REWRITE_REASONS 경로로만, 새 경로 추가 금지"를
  두 경로에 한해 푼다. ① price `REWRITE_REASONS += 'krx_official'` (2026-09-14 이후 price_history 교체 전용,
  실행 시점 검사 — `price_ingest.write_rows`). ② 재무 `REWRITE_REASONS = {'pit_reclassify'}` 신설
  (설계서 v1 §4, 구현은 다음 세션).
- 2026-12-17 | 사용자 승인 | **가격 원천 = KRX Open API 공식 OHLCV.** 신규 테이블 `krx_daily_ohlcv`(원본·재작성 금지),
  `price_hold`(이상 계수 보류). price_history 2026-09-14~12-16 교체 2,576개 사·164,142행, 보류 71개 사,
  9/14 이전 행 변경 0. 기록 `experiments/runs/2026.12.17._KRX_PRICE_SWITCH.md`.
- 2026-12-17 | 결정(구현 판단) | 호가 단위 미만의 기준가 차이는 수정 이벤트가 아니다 (스팩 등 비호가 종가의 반올림).
  가격 대상은 종전과 같이 `stocks.is_excluded = FALSE`.
- 2026-12-17 | 변경 | 일별 가격 증분 = KRX 경로. pykrx 증분(`collect_incremental`, 네이버 대 저장값 대조 → 전체
  재수집) 삭제 — 9/15~11/05 매일 1,600~1,900종목 전체 재작성의 원인. 수정 이벤트는 같은 원천(krx_daily_ohlcv)의
  기준가 비율로만 판정해 해당 종목 과거 행에 계수를 곱한다(`adj_detected`). pykrx 는 `--full` 명시 실행에만 남김.
  휴장 판정 = XKRX 달력(`exchange_calendars`, 서버 venv 설치). 거래일 0행은 실패(KrxDataNotReady).
- 2026-12-17 | 변경 | **"KST 19:00~19:45 조회 금지" 규칙을 flock 으로 대체.** 수집 묶음 `ops/daily_ingest.sh` 가
  `flock -x /tmp/backtest_ingest.lock` 하나로 가격·시총·상장폐지를 묶고(대기 상한 3시간, 초과 시 실패 알림),
  연구 실행은 같은 파일에 `flock -s`(대기 상한 2시간). end = 직전 XKRX 거래일 명시.
  상태 파일 `status/data_freshness.json`. 알림(portfolio 텔레그램 봇, 머리말 [backtest]) = 실패 / 2거래일 이상 지연 /
  수정주가 조정 종목 수 1줄 / 신규 가격 보류. 성공만 있는 날은 조용히.
- 2026-12-17 | 보류 | 크론 설치는 12/18 아침 KRX 게시 시각 시험(07:00·08:00·08:30) 결과로 시각 확정 뒤.
  12/17자 자료는 18:58·21:00 KST 모두 0행 → 당일 저녁 수집 불가. `dashboard.health` 30분 점검은 계속 정지.
- 2026-12-17 | 사용자 승인 | 재무 수정 설계서 **v1 확정·잠금** `docs/설계/DESIGN_PIT_AB_fix_v1.md`(`3c57da4`).
  `[첨부추가]` 판정은 미결: 접수번호가 원본 공시 자체라 "직전 버전 대비" 대조가 불성립하고, 대체 대조 10건 중
  6건이 저장값과 불일치(해석기 기준 차이 추정) → 조건대로 보고 후 결정.
- 2026-12-17 | 확인 | 서버 `/tmp/inspect2.py`: 소유 milmelmul, 생성 2026-12-07 07:18 UTC(portfolio 작업 파일군과 같은 시각대),
  내용은 portfolio `data/screen` JSON·DART 캐시를 읽고 출력만 함(쓰기 코드 없음). 첫 점검 때 작업 디렉터리가
  `/opt/stock-backtest` 라 첫 파일 읽기에서 FileNotFoundError 로 중단 → 쓰기 없음. `/tmp` 에 `inspect1.py`·`probe*.py`·
  `compare.py`·`liq.py`·`chk*.py` 도 같은 위험(이름 가로채기). 삭제는 사용자 확인 뒤.

### portfolio 영향 메모 (portfolio 저장소는 수정하지 않음)

- 키움 ka10081 9/14 이후 종가는 KRX 정규장 공식 종가가 아니다 (네이버와 같은 값, 당일 KRX 고가·저가 밖인 날 있음).
- ka10081 직접 사용: `src/collect/kiwoom_api.py`·`src/collect/history.py`(벤치마크 일봉), `src/analyze/reconstruct.py`
  (비수정 종가 upd_stkpc_tp=0 → stock_daily_prices), `src/screen/build.py`(`fetch_bars`, 수정종가 캐시),
  `src/screen/metrics.py`·`src/screen/trend.py`(거래대금·추세 지표), `src/screen/readme.py`, `src/store/db.py`,
  `src/thesis/factpack.py`·`src/thesis/prices.py`·`src/thesis/valuation_history.py`
- 캐시 경로: `data/screen/cache/prices/{code}.json` (PC `C:\dev\portfolio\...`, 서버 `~/portfolio/...`, 2026-12-07~11 생성분)
- backtest DB 가격을 읽는 곳(9/14 이후 값이 이번 교체로 바뀜): `src/screen/r6_study.py`·`r6_recheck.py`·`rebound_study.py`,
  `src/thesis/factpack.py`·`prices.py`·`valuation_history.py`·`disclosure_check.py`, `src/ops/server_status.py`
- R6 재현(cutoff 2026-11-05)은 9/14~11/05 가격이 들어간다 → 교체 전 값으로 만든 portfolio R6 결과와 차이가 날 수 있음.
