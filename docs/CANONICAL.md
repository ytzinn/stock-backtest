# CANONICAL — 현행 채택 설정과 성적

> ⚠️ **이 파일은 `scripts/make_canonical.py` 가 산출물에서 생성한다. 손으로 고치지 마라.**
> 고쳐야 할 값이 있으면 그 값을 만든 산출물이나 `docs/open_issues.yaml` 을 고쳐라.
> 판정 **논리·근거**는 여기 없다 — SPEC 이 SSOT 다.

## 채택 설정

| 항목 | 값 |
|---|---|
| 태그 | `F_pbr_ma200` |
| 종목 수 | **13** |
| 산출물 키 | `F_pbr_ma200_n13` |
| 랭킹 | `pbr` |
| 안정성 규칙 | R1, R2, R5, R6 |
| 모멘텀 기준 | `ma200` (ma_window=200, on_insufficient=reject) |
| HardFilter | 사용 |
| 팩터 스크리너 | 미사용 |
| RIM 밸류에이션 컷 | 미사용 |

필터 스택·모멘텀 기준은 `backtest/ablation.py` 의 `ABLATION_CONFIGS` 에서 읽는다 (산문이 아니라 파생물).

## 성적

구간 `SPEC15_T18_g1compat` (n=18, sha256 `d318d475e89c438d…`)

| 지표 | 값 | 출처 | 산출 일자 |
|---|---|---|---|
| 구간 CAGR (gross) | 15.6299% | `ablation/F_pbr_ma200_n13.json` | 2026-08-24T09:18:18 |
| 구간 CAGR (net) | 14.0077% | `ablation/F_pbr_ma200_n13.json` | 2026-08-24T09:18:18 |
| 완결 구간 수 | 18 | `ablation/F_pbr_ma200_n13.json` | 2026-08-24T09:18:18 |
| **일별 net CAGR** | — <br>⚠ n=18 구간의 일별 net CAGR 은 등재 산출물에 없다 (전 구간 값으로 메우지 않았다). | `daily_nav/summary.json` | 2026-08-25T11:02:52 |
| 일별 net MDD | -57.82% | `daily_nav/summary.json` | 2026-08-25T11:02:52 |
| 일별 net Sharpe | 0.557 | `daily_nav/summary.json` | 2026-08-25T11:02:52 |

Sharpe·MDD 의 SSOT 는 일별 NAV 다 (SPEC_13 §9-1). 구간 지표는 엔진 산술값이다.

## SPEC_10 하드 게이트

대상 `F_pbr_ma200_n13` · 귀무분포 `C_pbr_ma200_random_n13` (13종목) · 산출 2026-08-29 (조립 — 재계산 아님) · 구간 `SPEC15_T18_g1compat` (n=18, sha256 `d318d475e89c438d…`)

| 게이트 | 판정 | 근거 |
|---|---|---|
| G1 | **FAIL** | CAGR 15.63% vs 귀무 p95 17.97% |
| G2 | PASS | net 14.01% vs U 7.24%<br>⚠ U_pbr_path_ew 의 모멘텀은 MA 20/60, 채택안은 MA200 — 다른 유니버스의 동일가중과 견준다. SPEC_10 미해결 항목, dashboard/claims.KNOWN 등록분. 벤치마크 교체는 사전등록 게이트 정의 변경이라 이 세션에서 하지 않았다. |
| G5 | **FAIL** | 일별 net MDD -57.82% vs 한계 -45.00%<br>⚠ 낙폭 구간은 2018-05-14 → 2020-03-19 다. 저점이 2020-03 급락과 겹치나, 레짐 귀속은 이 산출물이 측정한 것이 아니다 (미해결 G5-MDD). 종목 수 축으로는 풀리지 않는 것이 실측됐다. |

## 라이브 신호 (dry-run)

| 항목 | 값 |
|---|---|
| 신호일 | 2026-08-10 |
| config_hash | `4fa366d612d1050f` |
| git_commit_sha | `0dfa0b17ca05` |
| 편입 종목 수 | 13 |
| 예상 회전율 | 92.31% |

## 상수

| 이름 | 값 |
|---|---|
| `RF` | 0.0263 |
| `RK` | 0.0873 |
| `OMEGA` | 0.62 |
| `VB_CAP` | 5.0 |

`backtest/configs/constants.py` 에서 import — 재선언 금지.

## 미해결 과제

| id | 심각도 | 내용 | 근거 |
|---|---|---|---|
| `G5-MDD` | high | 일별 net MDD 가 SPEC_10 G5 한계선을 위반한다. 종목 수 축으로는 풀리지 않는다 — 구간간 표준편차가 n 을 늘려도 이론값(1/√n)만큼 줄지 않아 전 종목이 같은 저PBR 팩터에 물려 있다 (n=1..20 곡선은 tape 절단 산출). | `experiments/analysis/n_stocks_curve.json` |
| `SECTOR-DATA` | high | 섹터 분류 데이터가 전무해 업종 집중도를 측정할 수 없다. 낙폭 원인 규명의 최대 병목이다 (pykrx 섹터 API 불작동 → DB 수동 입력 외 수단 없음). | `docs/검토/f_pbr_ma200_median_split.md` |
| `TAPE-ASYNC` | medium | run_ablation 이 지표를 갱신해도 대응 holdings tape 은 그대로다. tape 에 생성 시각·코드 SHA·소스 지표 해시가 없어 소비처가 stale 을 감지할 수단이 없다. tape 자체가 없는 태그도 있다. | `docs/설계/[이슈] 모멘텀필터_coverage_gate_미구현.md` |
| `CORR-GATE-003` | medium | universe_gate_pit 의 PK 에 시점 차원이 없어 정정 공시 이후 시점에는 게이트 판정이 stale 하다. | `docs/설계/SPEC_06_phases.md` |
| `SNAPSHOT-MARKET-FALLBACK` | medium | krx_daily_snapshot 이 멈춘 구간에서는 신규 상장 종목이 스냅샷에 없어 get_markets 가 stocks.market 로 조용히 대체되고, 시장 미상이면 KOSPI 기본 매도요율이 붙는다. 없으면 기본값으로 조용히 대체되는 이 저장소의 반복 패턴이다. 거래비용 산출에만 쓰이므로 판정을 바꾸지는 않으나, 스냅샷 정지가 이어지면 신규 상장이 쌓이며 잘못된 비용이 누적된다. | `backtest/data_access.py` |
| `RULE-SILENT-PASS` | low | R3·R4 는 fail-closed 로 닫혔고 나머지 네 규칙은 **선언된 정책**으로 여전히 결측을 통과시킨다. 이제 숨은 결함이 아니라 사전등록된 ablation 대상이다 — 정책을 뒤집으면 유니버스가 줄어 수익률 축이 함께 움직이므로 대조군 없이 바꾸면 안 된다. 범위는 property test 가 고정한다. | `tests/oracle/test_fail_closed_property.py` |
| `MKTCAP-FDR-FALLBACK` | low | market_cap_history 일부 행이 FDR **현재** 주식수를 과거에 소급해 만든 값이라 재수집 때마다 달라진다. 시총은 랭킹의 분자다. 현재 L2 유니버스에 닿는 것은 없다고 실측됐으나 그것은 오늘 기준이며, 커버리지 산출물의 고정 필드로 상시 노출시켜 두었다. | `experiments/analysis/2026.08.22._mktcap_reproducibility/` |
| `ADJ-CLOSE-MANUAL-CORRECTION-UNTRACKED` | medium | 과거 수정주가 보정이 사람 판단으로 DB 에 직접 반영됐고 코드·마이그레이션에 남아 있지 않다. price_history 를 재구축하면 그 보정이 조용히 사라져 RIM 유효성 판정이 되돌아간다. 보정 근거와 대상을 재적용 가능한 형태로 옮겨야 한다. | `docs/검토/2026.08.22._DATA_INTEGRITY_CLOSEOUT.md` |
| `SOURCE-NOTE-NAN-CAST` | medium | delisting_ingest 가 pandas NaN 을 str() 로 감싸 상폐 사유가 문자열 "nan" 으로 적재된다. 결측이 결측으로 표현되지 않고 값처럼 보이는 유형 — factor_screener 의 결측 -> 최하위 백분위와 같은 구조다. **단독으로 고치지 마라** — v10 유니크 키가 source_note 를 포함하는데, "nan" 을 NULL 로 바꾸면 Postgres UNIQUE 가 NULL 을 서로 다르게 취급해 제약이 조용히 무력화된다. NULL 전환과 COALESCE 기반 부분 인덱스 추가를 반드시 한 세트로 처리한다. | `ingest/delisting_ingest.py` |
| `INGEST-CRON-GAPS` | medium | 적재 경로 9개 중 6개가 crontab 에 등록돼 있지 않다 (DART 재무·공시, PIT 재무, DQ 게이트, KRX 상장 스냅샷, KRX 일별 스냅샷, 검증 로그). 상폐 이벤트가 3개월 반 멈춘 것과 같은 구조의 사고가 재발할 수 있다. 각 경로가 수동 실행이 맞는지, 자동화 대상인지 판단이 필요하다. | `experiments/analysis/2026.08.19._trade_halt_impact/ingest_coverage.csv` |
| `TAGMATRIX-MOMENTUM-LABEL-COLLISION` | low | 모멘텀 열 이름이 태그마다 유일해야 한다는 단언이 안정성 축 변형에서 깨진다. 모멘텀 규칙이 같은 두 태그는 같은 이름이 나오는 것이 맞으므로 결함은 표시 쪽이 아니라 단언 쪽일 수 있다. 이름에 축을 덧붙일지 단언을 완화할지는 사람이 판단한다 — 테스트를 통과시키려고 먼저 고치지 마라. | `tests/integrity/test_series_view.py` |
| `SUMMARY-JSON-STALE` | medium | CANONICAL 이 읽는 성적·게이트 표는 2026-08-29 에 등재 산출물 조립 경로로 옮겼다 — 그 세 파일은 더 이상 run_ablation 요약 JSON 에서 오지 않는다. 남은 범위는 셋이다. ① ablation/summary.json 은 시나리오 전체와 judgements 블록이 폐기 세대 그대로다 (CANONICAL 은 여기서 수치를 읽지 않고 키 존재만 본다. 한 키만 갈아 끼우면 judgements 와 어긋난 혼합물이 되어 손대지 않았다). ② daily_nav/summary.json 은 현행 채택안 태그만 조립분이고 나머지 태그는 폐기 세대다 — 파일 안 _composed 블록이 어느 키가 어느 세대인지 명시한다. ③ 폐기 세대 차단이 여전히 **경로 기반** 이라, 그 경로에 조립분이 놓인 지금도 가드는 무장한 채다. 경로만으로는 조립분과 재오염분을 구분할 수 없으므로 과잉 차단 쪽으로 두었다. 잔여 범위의 목록은 experiments/BASELINES.json 의 _status_20260829_composed 에 있다. | `experiments/runs/2026.08.29._CANONICAL_COMPOSE.md` |
| `ABLATION-REPRO-DRIFT-2024` | medium | 같은 코드·같은 섀도우 DB 로 tape 을 재생성하면 2024 이후 구간에서 필터 통과 종목 수가 줄어든다. 수익률 컬럼은 전 구간 동일해 성과 수치는 움직이지 않았고, 그래서 등재 기준선을 바꾸지는 않았다. 원인 미규명 — MOMENTUM-DRIFT-016600 과 같은 지문일 수 있으나 확인하지 않았다. 종목 단위로 규명하려면 현행 세대의 커버리지 산출물이 대조 상대로 필요해, 그 파일을 experiments/analysis/2026.08.29._plumbing/ 에 보존해 두었다 (README 에 용도 명시 — 정리 대상으로 오인하지 마라). | `experiments/analysis/2026.08.29._plumbing/README.md` |
| `NAME-BASED-TYPE-DETECTION` | low | 파일·레코드의 종류를 이름·접미사·패턴 매칭으로 판정하는 코드가 남아 있다. 이 저장소에서 같은 유형으로 다섯 번 틀렸다 — H1 결측 서명 오독, amount 변동을 정정으로 오독, 파일명 접미사로 요약 JSON 계열 오독, 이름 기반 금지 검사기가 이름 기반이었던 것, 그리고 file_digest 가 확장자로 텍스트·이진을 갈라 이진 등재 입력의 해시를 재현하지 못한 것. 전부 내용 기반 판별자로 고쳐졌다. 2026-08-29 에 **활성 위험 지점 하나가 닫혔다** — 폐기 세대 차단이 경로 집합 비교에서 내용 판정(scripts/analysis/generation)으로 바뀌어, 조립분 경로에 재실행 산출이 앉는 경로를 잡는다. 같은 세션에서 file_digest 도 내용 기반으로 바꿨다. 남은 미점검 지점 셋은 오분류해도 조용한 오염 경로가 없어 순위가 낮다 — canonical_state.collect 의 키 조립(f-string 태그 이름), dashboard/series.py 의 UNCOVERED 계열 분류, ingest 계열의 account_nm suffix 처리. | `experiments/runs/2026.08.29._GENERATION_BY_CONTENT.md` |
| `XSEC-GATE-COMBINATION-RULE` | medium | SPEC_15 사전등록이 게이트 셋을 나열했으나 셋을 하나의 PASS/FAIL 로 합치는 규칙을 적지 않았고, 조합별 해석표는 그 단일 판정을 키로 쓴다. 본 측정에서 게이트 하나가 나머지와 갈려 공백이 실제로 문제가 됐다. 두 읽기(primary 게이트만 / 전부 충족)가 각각 다른 행을 가리키지만 **두 행의 다음 행동은 같다** — 채택도 폐기도 하지 않는다. 그래서 결과를 본 뒤 임의로 고르지 않고 남긴다. 다음 SPEC 은 게이트 결합 규칙을 사전등록에 명시해야 한다. | `experiments/runs/2026.08.26._XSEC_OFFICIAL.md` |
| `MOMENTUM-DRIFT-016600` | medium | 상폐되지 않은 종목 하나의 모멘텀 판정이 두 구간에서 바뀌었다. 같은 코드·같은 섀도우 DB 로 며칠 간격을 두고 tape 을 재생성했을 때 드러났고, 편입 종목은 전 구간 동일해 성과 수치는 움직이지 않았다. 등재 기준선에 이미 반영된 상태다. 모멘텀은 가격 이력에 의존하므로 소스가 과거를 회수하는 중이라면 같은 유형이 더 있을 수 있다 — 데이터 지평 절의 세 번째 축이 활성이라는 신호일 수 있으나 실측하지 않았다. 원인 규명 전에는 재현성 주장을 종목 단위로 하지 마라. 2026-08-29 재현 대조에서 같은 지문이 다시 나왔다 — 수익률은 안 움직이는데 필터 통과 개수만 최근 구간에서 감소했다. 한 건일 가능성이 있으나 확인하지 않았다. 그 관측은 ABLATION-REPRO-DRIFT-2024 로 따로 등재했다. 두 항목이 같은 원인인지도 아직 모른다 — 같다고 가정하고 한쪽만 규명하지 마라. | `experiments/runs/2026.08.29._PLUMBING.md` |
| `DOTENV-CWD-SILENT-5433` | high | 워크트리 밖(예 /tmp)에서 실행된 스크립트는 load_dotenv 가 그 워크트리의 .env 를 찾지 못하고, get_connection 이 선언 없이 운영 DB 기본값으로 붙는다. 섀도우 실험 중 운영 DB 에 접속하는 경로이며, 실패하지 않고 조용히 성공하기 때문에 결과가 오염돼도 드러나지 않는다. 2026-08-25 에 assert 로 한 번 걸렸다. 기본값을 두지 말고 미설정 시 예외를 던지게 하는 것이 근본 대책이다. | `ingest/connection.py` |
| `RF-ERP-SENS` | low | 할인율 r 이 고정값이라 출처가 불명확하고, 저금리 구간에서 기업가치를 과대 추정할 위험이 있다. 민감도 분석 미실시. | `docs/설계/SPEC_04_models.md` |
| `PIT-A` | high | FY/H1 사업연도를 보고서명의 (YYYY.MM) 이 아니라 접수월로 분류한다. 전년도 사업보고서의 사후 정정분이 7월 이후 접수되면 당해 연도 FY 로 들어가 financials_pit.available_from(= MIN(rcept_dt)) 이 결산기말보다 앞서는 행이 생긴다. 분기보고서는 이미 (YYYY.MM) 기준으로 고쳐져 있고 FY/H1 만 남았다. 발견 경위 DATA_PROBE_02b (research/disclosure-events, 6ac0621). 의심 위치 ingest/dart_ingest.py _upsert_disclosures 의 연도 역산 분기, pit_loader.resolve_dates. 수정 보류 — 영향 진단(diag/pit-fy-h1) 선행. | `docs/설계/DIAG_PIT_FYH1_prereg.md` |
| `PIT-B` | high | Q1/Q3 에는 정정 추적이 없다. disclosures.is_amendment 표시와 original_amount 가 비어 있어, 값은 정정 후 최종본인데 available_from 은 최초 제출일로 붙는다. 발견 경위 DATA_PROBE_02b (research/disclosure-events, 6ac0621). 의심 위치 ingest/amendment_checker.py 대상 조건(FY/H1 한정), disclosures.is_amendment 산출 경로, pit_loader.resolve_dates. 수정 보류 — 영향 진단(diag/pit-fy-h1) 선행. | `docs/설계/DIAG_PIT_FYH1_prereg.md` |
| `PIT-REISSUE` | high | 이 파일의 성적·게이트 판정과 SPEC_15 결론은 재발행 전까지 보류다. DIAG-PIT-FYH1 해석표 1행(덮어쓰기 S1 + 유니버스 도달 있음)이 적용돼 기존 IC·FM·게이트 결과에 lookahead 오염이 확인됐다. PIT-A·PIT-B 수정 후 전면 재발행으로 해소한다. (2026-12-17 사용자 승인) | `docs/설계/DIAG_PIT_FYH1_report.md` |

이 표의 원본은 `docs/open_issues.yaml` 이다. 거기를 고쳐라.

## 소스 지문

재생성 시 이 해시가 그대로면 내용도 그대로다. 생성 시각·mtime 은 일부러 찍지 않는다 — 매번 달라져 멱등성 검사를 무력화한다.

| 파일 | sha256(앞 16) |
|---|---|
| `experiments/ablation/summary.json` | 555e21eeb47202ae |
| `experiments/ablation/F_pbr_ma200_n13.json` | 71b3aae771d79dce |
| `experiments/daily_nav/summary.json` | eb08ccb446ea00a1 |
| `experiments/robustness/gate_results_F_pbr_ma200_n13.json` | 98120b9ca6844ccc |
| `experiments/live/dryrun/manifest.yaml` | 7f3064fff5799ce0 |
| `docs/open_issues.yaml` | e6faf0ef7fba0906 |
