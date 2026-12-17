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

## 2026-12-17 — 후속 결정·측정 (사용자 지시 1~6)

- 2026-12-17 | 사용자 승인 | **`[첨부추가]` → `is_amendment = FALSE` 확정.** 근거: 접수번호가 원본 보고서 자체이고
  같은 기간 앞선 공시가 없다 (DB 2017년 이후 381건 중 378건 앞선 공시 부재, 3건은 앞선 공시 XBRL 부재.
  DART 목록 `last_reprt_at` N·Y 24건 모두 앞선 공시 부재, 033790·061250 원문 목록 확인).
- 2026-12-17 | 확인 | 대체 대조 불일치 6건 판정 = **6건 모두 저장값 정상, XBRL 해석 오류** (DART `fnlttSinglAcntAll` 원 행 대조).
  007340 H1 매출액(저장 = 누계 2,266,973,563,000, XBRL 3.24조), 377740 Q3 순이익·매출액(XBRL 천원 반올림),
  035200 H1·128940 Q3 배당금지급(XBRL 이 자본변동표 요소 선택), 014680 Q1 매출액·순이익(다른 문맥·자본변동표 구성 요소),
  029480 H1 영업CF(다른 문맥). 원인: `xbrl_mapper._resolve_period` 가 문맥 종료일만으로 당기를 판정.
  ※ 뷰어 원문 대조는 하지 않았다 (API 원 행 기준).
- 2026-12-17 | 확인 | **저장값 쪽 영향**: 같은 해석기로 채운 기존 `financials.original_amount`(FY 65,058행·H1 8,285행)에 같은 유형 존재.
  전체 기준 — 부호 반전 152행(배당금지급 149), 1,000원 미만 차이 173행, 기타 차이 2,996행(진짜 정정과 해석 오류 혼재, 미판정).
  **백테스트가 읽을 수 있는 행**(`financials_pit`, `amendment_from` 있음, 원본 ≠ 정정) — 부호 반전 48행·48키
  (배당금지급 46·당기순이익 2), 반올림 52행·35키, 기타 1,035행·550키(자본총계 378·당기순이익 210·영업이익 63 등, 미판정).
  수정하지 않음. 기타 차이 판정에는 원 공시 문서 대조 필요 — PIT-A/B 실행 세션에서 해석기 수정과 함께.
- 2026-12-17 | 사용자 승인 | 비12월 결산 키: 유니버스 유지 + 플래그. 재발행 때 제외 버전 민감도 1회 (설계서 v1 부록 A).
- 2026-12-17 | 사용자 승인 | 서버 `/tmp` portfolio 임시 스크립트 9개를 `~/archive/tmp_portfolio_20261217/` 로 이동
  (inspect1·inspect2·chk·compare·liq·probe·probe2·probe3·probe_rebound, `MANIFEST.txt` 에 소유자·시각·크기·sha256).
  `/tmp` 에 같은 12/07 portfolio 작업분 6개(scan_contra·tr·try_company·uniq_debt·v3ev·xchk)가 더 있다 — 승인 범위 밖이라 그대로 둠.
  ※ 같은 날 내 작업 디렉터리 `~/.ingest_work/six.py` 가 `six` 라이브러리를 가로챈 일이 있었다(이름 변경으로 해소).
  서버 임시 스크립트는 `python -I` 로 실행한다.
- 2026-12-17 | 실행 | `price_hold` 4개 사(11/05 이후 수정 이벤트, 기존 `adj_detected` 경로): 9/14 이전 행 × 계수 + 9/14 이후 교체.
  114810(유상증자 권리락 0.955581, 9/14 이전 3,087행), 192440(무상증자 0.338439, 2,910행), 290740(무상증자 0.5, 1,973행),
  417180(무상증자 0.770053, 918행). 9/14 이후 각 64행. 바뀐 행은 이 4개 사뿐, 적용 후 9/11 연속성 일치. 활성 보류 67개 사.
- 2026-12-17 | 보류(승인 대기) | `price_hold` 67개 사 처리안 — 표는 `experiments/runs/2026.12.17._KRX_PRICE_SWITCH.md` §3.
  A 47(병합·분할 공시 있음, 기존 이력 반영됨 → 9/14 이후 교체만), B 16(공시 있음, 11/06 이후 이벤트라 미반영 →
  9/14 이전 행 × 계수 + 교체), D 2(결정 공시 없음, 재평가 → 비수정), E 2(판정 보류: 038060 루멘스, 099520 DGI).
- 2026-12-17 | 변경 | `data_freshness.json` 에 활성 보류 종목·마지막 가격일과 "가격 결측(데이터 보류) — 상장폐지·거래정지 아님" 표시.
  연구 run_meta 는 이 블록을 그대로 옮긴다 (연구 저장소 구축 때 반영).
- 2026-12-17 | 확인 | 종목 마스터: KRX 응답 중 활성 `stocks` 밖 152개 = stocks 제외 89(스팩 64·리츠 25) + 미등록 스팩 13 + 우선주 1 +
  **보통주 49**(9/11 이후 신규 상장 27, 9/11 이전 상장 22 = 8/13 상장 스냅샷 수록 16 + 8/14~9/10 상장 6).
  `[정정 2026-12-17]` 종전 "신규 32 / 스냅샷 수록 17"은 KRX 원본 첫 날만으로 나눈 오산. 마지막 마스터 갱신 2026-07-14(상폐 적재분 제외),
  `krx_listing_snapshots` 최신 2026-08-13. 증분 갱신 경로 부재 — `scripts/rebuild_stocks_from_krx.py` 는 재무 테이블까지
  TRUNCATE 하는 전면 재구성이라 일별 사용 불가.

## 2026-12-17 — 승인 실행 (사용자 지시 1~5)

- 2026-12-17 | 사용자 승인 | CLAUDE.md 수정 커밋(`a746c1e`): "KST 19:00~19:45 실행 금지" → flock 규칙, "공식 수치는 크론 동결
  스냅샷에서만" → 실행 내내 `flock -s` + run 기록에 `data_freshness.json` 사본·테이블별 MAX(updated_at), 재작성 경로 목록,
  KRX 공식 가격 경로, 서버 스크립트 `python -I` · 작업 디렉터리 `~/.ingest_work`.
- 2026-12-17 | 확인 | 수집 실패일 따라잡기: 증분은 `krx_daily_ohlcv` 마지막 날 다음 ~ end 의 XKRX 거래일 **전부**를 날짜별 커밋으로
  받는다(`price_ingest.days_to_collect`) → 잠금 대기 초과로 거른 날은 다음 실행이 자동 보충, 중간 실패 뒤에는 실패한 날부터 재개.
  시총은 price_history 새 날짜 기준이라 함께 따라온다. 보충 로직 추가 불필요, 테스트로 고정.
- 2026-12-17 | 사용자 승인·실행 | `price_hold` A 47·B 16·D 2 처리 (`scripts/resolve_price_hold.py`, 판정 파일 서버
  `~/.ingest_work/hold_decisions.json`). 백업 `~/backups/pre_hold_master_20261217/t.dump`(복원·음성 대조 통과).
  바뀐 행: 65개 사, 9/14 이전 39,984행(= B 계획, A·D 는 0), 9/14 이후 4,160행(A 3,008·B 1,024·D 128 — 11/06 이후 빈 날짜 포함).
  다른 종목 0. 65개 사 모두 적용 후 9/11 연속성 일치. 활성 보류 = E 2개 사(038060 루멘스, 099520 DGI).
- 2026-12-17 | 사용자 승인·실행 | 종목 마스터 증분 `ingest/stock_master_ingest.py`(추가만) — `daily_ingest.sh` 가격 수집 앞 단계.
  12/16 기준 63개 추가: 보통주 49·우선주 1(0220WL)·스팩 13(is_excluded). 상장일은 원본 구간 안 첫 거래일이 있는 34개만.
  신규 종목 가격 최초 수집 `scripts/backfill_new_stocks.py`: 49개 사 3,267행 삽입(기존 행 변경 0).
  9/11 이전 상장 22개(보통주 21 + 우선주 0220WL; 보통주 = 8/13 스냅샷 수록 16 중 이력이 있던 0011T0 제외 15 + 8/14~9/10 상장 6)는
  pykrx ≤9/10 + KRX ≥9/11, 22개 모두 9/11 비율 1.000000. 9/11 이후 상장 27개는 KRX 구간만.
  ※ 지시의 "17종목"은 종전 보고의 오산(위 정정)에서 나온 수다.
- 2026-12-17 | 발견 | 0011T0(채비): price_history 에 2026-04-29~05-21 15행만 있고 5/22 이후 공백. 이력이 있어 신규 백필 대상에서 빠졌고,
  일별 수집은 다음 거래일부터만 채운다 → 처리안 필요(5/22~9/10 pykrx + 9/11~ KRX, 연속성 검사).
- 2026-12-17 | 사용자 승인·실행 | `/tmp` 나머지 6개(scan_contra·tr·try_company·uniq_debt·v3ev·xchk) 이동, MANIFEST 갱신(15개).
- 2026-12-17 | 사용자 승인 | `original_amount` 해석기 오류는 이번 세션 무수정. 설계서 v1 부록 B(범위·영향표·순서·자본총계 우선·재발행 포함).

## 2026-12-17 — 가격 결측 전수 검사 (사용자 지시)

- 2026-12-17 | 사용자 승인 | 0011T0 처리 범위: 전수 결측 검사 → 수집 실패 결측만 채움(정지 구간 제외, 9/10 이전 pykrx·9/11 이후 KRX,
  경계 연속성, 기존 행 변경 0) → 일별 검사 추가. 단 결측 종목 20개 초과 또는 원인 미분류 시 채우기 전 보고.
- 2026-12-17 | 확인 | 결측(스냅샷 상장 행 있음·price_history 없음, 활성 종목) 45,986쌍·1,583개 사. 수집 실패 2개 사(0011T0 5/22~12/16 106일,
  047820 5/11~5/21 9일, 모두 거래 있음), 데이터 보류 2개 사(038060·099520, 11/06~), pykrx 소스 지평 1,582개 사(2014-01-02~02-13).
  표: `experiments/runs/2026.12.17._KRX_PRICE_SWITCH.md` §5. → **조건 해당, 채우기 보류.**
- 2026-12-17 | 실행 | 일별 검사 추가(`530ae05`): data_freshness 단계에서 그날 KRX 거래가 있는데 price_history 행이 없는 활성 종목(보류 제외)을
  오류로 기록하고 알림. 12/16 기준 양성 대조 = 0011T0 검출. 채우기 전까지 매 실행 알림이 간다.
