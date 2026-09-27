# DIAG-PIT-FYH1 사전등록 — PIT-A(FY/H1 연도 오분류)·PIT-B(Q1/Q3 정정 추적 부재) 영향 진단

> 성격: **특성화 진단 전용. 코드 수정·백테스트·게이트 재실행 없음.**
> 브랜치 `diag/pit-fy-h1` (master `027aff6`에서 분기). 이슈 등록 커밋 `99e16c0`.
> 라벨: `[검증된 사실]` / `[Claude 의견]` / `[확실하지 않은 사실]`.
>
> **이 커밋 이전에 Q-A2~Q-B1의 영향·도달 데이터를 조회하지 않았다.** 예외 두 가지를 밝혀 둔다.
> (1) DATA_PROBE_02b(`6ac0621`)에서 "12월 결산사 FY·H1·Q3의 `available_from ≤ 기간말` 연도별 건수"와
>     사례 3건(001210·004920·005070)을 이미 봤다. 이 수치는 Q-A2의 부분집합이며, 이 사전등록의 정의가
>     그 수치를 보고 고른 것이 아님을 아래 §2의 근거(코드 경로)로 밝힌다.
> (2) 조작적 정의를 고정하려고 코드만 읽었다(§1). DB 영향 데이터·산출물 내용은 읽지 않았다.

---

## 0. 지시문 전제와 실제의 차이 (진단 전 기록)

| 지시문 전제 | 실제 | 처리 |
|---|---|---|
| 기존 전략 `F_pbr_no_r3r4`가 SPEC_15로 평가됨 | `[검증된 사실]` `docs/CANONICAL.md` 산출물 키는 `F_pbr_ma200_n13`이다. 등록부 `experiments/BASELINES.json`의 `shadow_20260819`에 등재된 tape·패널도 전부 `F_pbr_ma200_n13`이다. `F_pbr_no_r3r4`는 `backtest/ablation.py` 태그로만 있고 등재 export가 없다 | 등재 산출물 `F_pbr_ma200_n13`을 대상으로 한다. `F_pbr_no_r3r4`는 export가 없어 측정하지 않는다 |
| 라이브 섀도우 매니페스트 #24 | `[검증된 사실]` 로컬·서버(`/opt/stock-backtest`, `~/stock-backtest-shadow`) 모두 `experiments/live/`에 `dryrun/manifest.yaml`만 있다(signal_date 2026-08-10, report_type H1, strategy `F_pbr_ma200 v1.0 n=13`). 문서상 #24는 SPEC_11 §5의 2026-08-19 H1 리밸런싱이다 | Q-A4 대상은 이 dryrun 매니페스트다. "#24 확정본 없음"을 결과에 명시한다 |
| CLAUDE.md의 AUDIT MODE 프로토콜 | `[검증된 사실]` 블록은 2026-07 감사 종료 시 CLAUDE.md에서 삭제됐다. 원문은 `docs/audit/AUDIT_04_CLAUDE_MD.md`에 있다 | 원문의 핵심 원칙을 적용한다: 기존 결과 = 기록된 동작, 프로덕션 코드 무수정, 5433 접속 금지, push 금지 |
| `SPEC_16_DECISIONS.md`에 D6·D7 추가 | `[검증된 사실]` 어느 브랜치에도 없다 | Part A 중단. 순서를 바꿔 만들지 않는다 |

---

## 1. 코드 경로 (측정 전 판독, 커밋 `027aff6` = tape 커밋 `0ac7245`와 해당 파일 동일)

`[검증된 사실]` `git diff 0ac7245 master -- backtest/data_access.py backtest/engine.py backtest/configs/schedule.py ingest/pit_loader.py ingest/dart_ingest.py` 결과는 빈 출력이다.

1. **연도 분류** — `ingest/dart_ingest.py` `_classify_disclosure`(L592-628)·`_upsert_disclosures`(L649-684)
   - 분기보고서는 `(YYYY.MM)`을 파싱한다.
   - 사업보고서·반기보고서는 `period_year=None`을 돌려주고, 호출부가 **접수월로 연도를 역산**한다(L671-677). FY는 1~6월 접수면 전년, 7~12월 접수면 당해이고, H1은 접수연도다.
2. **값** — `financials`는 `(ticker, year, report_type, fs_div, account_nm)`당 한 행이다. `fnlttSinglAcntAll`이 주는 **최신 버전**으로 upsert된다(`pit_loader.py` L43-44 주석: "financials.amount는 DART가 주는 최신 버전"). `original_amount`는 `amendment_checker`(대상 `report_type IN ('FY','H1')`, L66-73)와 `xbrl_historical_ingest`가 채운다.
3. **날짜** — `pit_loader.resolve_dates`(L47-62): `available_from = MIN(rcept_dt)`, `amendment_from = MAX(rcept_dt) FILTER (WHERE is_amendment)`(단 `> MIN`일 때만). 둘 다 `disclosures`의 `(ticker, year, report_type)` 묶음 기준이다.
4. **시점 조회** — `backtest/data_access.py`
   - `load_pit_by_year`(L371-445): `available_from ≤ d`인 연도 중에서 고른다. 유효값은 L411-421에서 정한다:
     - `amendment_from ≤ d` → `amount`
     - `amendment_from` 있음 + `original_amount` 없음 → NULL
     - `original_amount` 있음 → `original_amount`
     - 그 외 → `amount`
   - `load_gate_passed_tickers`(L292-368)와 `load_pit_series_ttm`(L468-519)은 `fiscal_year`가 주어지면 **정확한 연도**를 쓴다.
5. **리밸런싱 지점** — `backtest/configs/schedule.py` L36-54: 반기 캘린더에서 4월은 `FY, fiscal_year=d.year-1`, 8월은 `H1, fiscal_year=d.year`다. `scripts/run_ablation.py`는 `BacktestEngine.run(rebalance_points)`로 이를 전달한다(`engine.py` L119-125).
6. **소비처** (확인한 범위)
   - 1/PBR: `ablation.py` L577-585가 `pit_series[ticker][0]['자본총계']`를 쓴다(`equity_mode='total'`).
   - R1·R2: `stability_filter.py` L225-263이 자본총계·부채·차입금을 쓴다.
   - R5·R6: adjROE(L310-320)가 NI·CFO·지배기업소유주지분을 쓴다.
   - H1 앵커의 TTM은 `FY_{y-1} − H1_{y-1} + H1_y`이고, BS는 `H1_y` 스냅샷이다(`_make_ttm` L522-541).

`[Claude 의견]` 위 경로에서 **결함 A가 전략에 닿을 수 있는 통로는 두 가지**다. 영향 수치를 보기 전에 고정한다.
- **A-1 (조기 노출)**: 오분류된 과거 연도 정정 공시가 키 `(t, y, R)`의 `available_from`을 실제 당기 보고서 제출일보다 앞당긴다. 리밸런싱일 `d`가 둘 사이에 있고 그 앵커가 `fiscal_year=y, report_type=R`을 요청하면, 아직 공개되지 않은 당기 값이 쓰인다. 실제 보고서가 `d` 이후에 나온 **지연 제출사**에서만 생긴다.
- **A-2 (정정 보호 누락)**: 정정 공시가 원래 기간 `(t, P, R)`이 아니라 다른 연도로 분류되면 `(t, P, R)`의 `amendment_from`에 잡히지 않는다. 그러면 `d` 이후에 나온 정정이 반영된 최신 `amount`가 `d` 시점에 그대로 쓰인다.

---

## 2. 고정 입력

- DB: 섀도우 5436, readonly 세션만 쓴다. 스크립트는 `ingest.connection`을 import하지 않고 `127.0.0.1:5436`에 직접 붙으며, 포트를 assert한다(`DOTENV-CWD-SILENT-5433` 회피).
  `[확실하지 않은 사실]` 섀도우 DB는 tape 생성(2026-08-16) 이후에도 변했을 수 있다. 이 진단의 `financials_pit`·`disclosures`는 **현재 상태**이지 tape 생성 시점 상태가 아니다. 결과에 이 한계를 병기한다.
- 산출물(등록부 `shadow_20260819`, `local_root=experiments/_baselines/shadow_20260819`). 실행 시 sha256을 등록값과 대조하고, 불일치하면 중단한다.
  - 선정 포트폴리오: `experiments/ablation/F_pbr_ma200_n13_holdings.json`
  - 순위 산출 유니버스: `experiments/panel/panel_F_pbr_ma200_n13_L3R.parquet`(SPEC_15 primary 계층 L3ᴿ). 참고로 `…_L0.parquet`도 병기한다.
- 리밸런싱일: `SPEC15_T19_primary` (n=19, sha256 `7b1d7489522f87478c2f3feef89e67eee768f39a63364eed33d381c772b12e2b`, 출처 `experiments/analysis/2026.08.25._xsec_prelim/a0_period_set.json`). 규약 `sha256("\n".join(sorted(dates)))`으로 재계산해 대조한다.
  `SPEC15_T18_g1compat`(sha256 `d318d475…`)은 부분집합이므로 병기만 한다.
- 라이브: `experiments/live/dryrun/manifest.yaml`. 로컬본과 서버 두 워크트리본의 sha256을 대조한다.

---

## 3. 조작적 정의

- **기간말** `pend(t, y, R)`: `stocks.fscl_month = 12`면 FY는 `y-12-31`, H1은 `y-06-30`, Q1은 `y-03-31`, Q3는 `y-09-30`이다.
  `fscl_month`가 12가 아닌 종목은 연도 관례가 코드에 정의돼 있지 않다(`schedule.py`는 12월 결산을 가정한다). 그래서 1차 집계에서 빼고 건수만 따로 보고한다. `fscl_month`가 NULL이면 "판정 불가"로 따로 센다.
- **영향 키 (A-1 후보)**: `financials_pit`에서 `report_type ∈ {FY, H1}`이고 `available_from < pend`인 `(t, y, R)`. `=`인 건은 따로 보고한다.
- **오분류 공시**: `disclosures`에서 `report_nm`의 `(YYYY.MM)`으로 정한 기간 연도 `P`(FY는 12월 결산 `P = YYYY`, H1도 `P = YYYY`)가 저장된 `year`와 다른 `FY/H1` 행.
- **실제 당기 최초 제출일** `true_first(t, y, R)`: 오분류를 바로잡은 기준(`report_nm` 기간)으로 `(t, y, R)`에 속하는 공시 중 가장 이른 `rcept_dt`. 정정 접두어 유무는 따지지 않는다.
- **조기 노출 (A-1)**: 리밸런싱일 `d`에서 `available_from ≤ d < true_first`. `true_first`가 없으면(당기 보고서가 DB에 없음) `d ≥ available_from`인 한 조기 노출로 센다(fail-closed).
- **정정 보호 누락 (A-2)**: 오분류 공시 `c`(기간 `P`, 접수일 `c.dt`)에 대해 키 `(t, P, R)`의 `amendment_from`이 `c.dt` 이상이 아니면 누락이다. 리밸런싱일 `d`에서 `true_first(t, P, R) ≤ d < c.dt`이고 그 시점 유효값이 `amount`면(`load_pit_by_year` 규칙 적용) **정정 반영값 선사용**으로 센다.
- **경로 사용 (used)**: 날짜 `d`의 앵커 `(R_d, fy_d)`가 실제로 그 키를 읽는 경우다. 대상 키는 다음과 같다.
  - FY 앵커: 게이트 `(t, fy_d, FY)`, TTM `(t, fy_d−k, FY)` (k=0,1,2)
  - H1 앵커: 게이트 `(t, fy_d, H1)`, TTM `(t, fy_d−k, H1)` (k=0..3), `(t, fy_d−1−k, FY)` (k=0..2)

  경로를 정할 수 없으면 "노출(visible)"로 센다(fail-closed).
- **Q-A3(a)**: 날짜 `d`에서 L3ᴿ 패널의 종목 중 "경로 사용 + (조기 노출 또는 정정 반영값 선사용)" 키를 가진 종목 수. **Q-A3(b)**: 같은 조건으로 holdings에 든 종목 수.
- **저장값 출처 (Q-A2)**: 영향 키마다 다음 순서로 판정한다.
  1. `source_rcept_no`의 `report_nm` 기간이 `y`면 (ii), 기간이 오분류 공시의 기간(`P≠y`)이면 (i).
  2. `source_rcept_no`로 판정되지 않으면 핵심 4계정(자본총계·매출액·영업이익·당기순이익)을 `(t, y−1, R)` 저장값과 비교한다. 전부 같으면 (i)에 가깝다고 보고, 다르면 (ii)에 가깝다고 본다. 이 결과는 `[확실하지 않은 사실]`로 표기한다.
  3. 층화 표본 최대 30키는 OpenDART `fnlttSinglAcntAll`(해당 `bsns_year`·보고서 코드, 저장된 `fs_div`)로 대조한다. API는 최신 버전을 주므로 이 대조로 (ii)를 확인할 수 있지만 "원본 대비"는 아니다.

---

## 4. 진단 질문 (지시문 그대로 + 위 정의 적용)

**Q-A1. 덮어쓰기 의미론** — 같은 `(corp, 기간)` 키에 여러 제출이 오면 값과 `available_from`이 각각 어떻게 정해지는가.
- 경로: `_upsert_disclosures` → `financials`/`disclosures` → `pit_loader.resolve_dates` → `load_pit_by_year`.
- 판정 범주:
  - **S1**: 값은 최신 제출로 덮어쓰고 `available_from`은 최초를 유지 → lookahead
  - **S2**: 값과 `available_from`을 함께 갱신 → lookahead 없음, 중간 기간에 오표시
  - **S3**: 제출별로 별도 행 → 시점 조회 규칙에 따라 S1 또는 S2와 동치이며, 어느 쪽인지 명시
- **코드 판독과 데이터 실증이 모두 필요하다.** 데이터 실증은 영향 키 사례 3건에서 `available_from`, 공시 목록, `source_rcept_no`, 저장값과 API 대조로 한다. 둘이 불일치하면 "판정 불가"로 멈춘다.

**Q-A2. 영향 행 전수** — FY·H1에서 `available_from < pend`인 행을 연도별로 전수 집계한다. 각 행의 저장값 출처((i)/(ii))를 판정하고, 올바른 기간 칸에 그 정정이 반영됐는지(= A-2 누락 여부)를 본다.

**Q-A3. 전략 도달** — 19개 리밸런싱일마다 (a) L3ᴿ 유니버스와 (b) holdings에서 도달 종목 수를 A-1과 A-2로 나눠 센다. 영향 필드 경로(1/PBR·R1·R2·R5·R6·TTM)를 함께 표시한다. 기존 export를 읽기만 하고 재실행하지 않는다.

**Q-A4. 라이브 매니페스트** — dryrun 매니페스트(signal 2026-08-10, H1)에 대해 확인한다.
- 입력 경로가 FY·H1 행을 쓰는지 (코드)
- 선정 13종목과 pbr_scores 종목 중 2026-08-10 시점에 A-1/A-2에 해당하는 키가 있는지 (현재 DB로 근사, 한계 병기)
- FY2025 정정분이 FY2026으로 분류됐는지와 `financials_pit`에 `(t, 2026, FY)` 행이 있는지

매니페스트에는 쓰지 않는다.

**Q-B1. Q1·Q3 정정 규모**
- 1차: 섀도우 `disclosures`에서 `report_type ∈ {Q1, Q3}`이고 `report_nm`이 `[기재정정]`/`[첨부정정]` 등 `[`로 시작하는 행을 연도별로 센다.
- 검증: OpenDART `list.json`, 상세유형 A003, `last_reprt_at=N`, corp_cls 없음. 2016~2025 각 연도에서 1개월 창을 층화 표본으로 뽑아 DB와 API의 정정 건수를 대조한다. 전수가 아님을 명시한다.
- 경로: 반기 캘린더 앵커(4월 FY, 8월 H1)가 Q1·Q3 키를 읽는지 코드로 판정한다.
- 도달: 경로가 있으면 A-3과 같은 방식으로 센다. 경로가 없으면 0으로 기록하고 근거를 코드 라인으로 든다.

---

## 5. 해석표 (사전 고정, fail-closed)

| 관측 | 판정 |
|---|---|
| Q-A1 = S1(또는 S1 동치 S3) **그리고** Q-A3(a) ≥ 1 | 기존 IC·FM·게이트 결과에 lookahead 오염 → 수정 후 **전면 재발행 필요**. SPEC_15 결론은 재발행 전까지 "보류" |
| Q-A1 = S1 그리고 Q-A3(a) = 0 | 결함은 있으나 기존 결과에 도달하지 않음 → 수정만, 재발행 불요 |
| Q-A1 = S2(또는 S2 동치 S3) 그리고 Q-A3(a) ≥ 1 | lookahead는 없으나 오표시 데이터 사용 → 수정 후 재발행 여부는 영향 규모를 보고 채팅에서 결정 |
| Q-A1 판정 불가 | 멈추고 보고 |
| Q-A4에서 #24 선정에 영향 행 사용 확인 | 라이브 관측 해석에 주석 필요 → 매니페스트 무변경, 채팅에서 처리 결정 |
| Q-B1에서 정정된 Q1·Q3가 TTM·필터 경로로 Q-A3(a)에 ≥ 1건 도달 | 정의상 lookahead 존재 → 수정 대상. 재발행 여부는 A 결과와 합쳐 결정 |

적용 규칙:
- 문턱을 "≥ 1"로 둔 이유: 규모 판단은 수정 후 재산출 비교로만 할 수 있다. 수정 전에 "작아서 무시"라고 판정하는 것은 fail-open이다.
- Q-A3(a)는 A-1과 A-2의 **합**으로 판정한다. 둘을 나눈 수치는 보고용이다.
- DB 상태 한계(§2) 때문에 "현재 DB로는 0"이 "tape 생성 시점에도 0"을 뜻하지는 않는다. Q-A3(a)=0이면 판정은 "0(현재 DB 기준)"으로 적고, 해석표 2행을 적용하되 이 한계를 병기한다.

---

## 6. 실행 규칙

- 순서: Q-A1 → Q-A2 → Q-A3 → Q-A4 → Q-B1.
- OpenDART 상한 800건: Q-A1·Q-A2 대조 ≤ 120, Q-B1 ≤ 600, 예비 80. `last_reprt_at=N`, corp_cls 필터 없음. 020이 나면 중단한다.
- 스크립트는 서버 `/tmp/diag_pit/`에 두고 커밋하지 않는다. 결과 보고서는 `docs/설계/DIAG_PIT_FYH1_report.md`에 쓴다.
- 산출물 sha256이 등록값과 다르거나 period_set sha256이 다르면 중단한다.
