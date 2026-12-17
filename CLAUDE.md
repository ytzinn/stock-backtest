# stock-backtest — Claude Code 지침

## 프로젝트 개요
RIM(잔여이익모델) 기반 한국 주식 멀티팩터 백테스트 머신.
전체 설계는 MASTER.md → `docs/설계/SPEC_0N_*.md` 순서로 읽어라.
(설계서는 `docs/설계/`, 검토 기록은 `docs/검토/`, 감사 아카이브는 `docs/audit/`.)

## 실행 환경
- **코드 작성**: Windows 11 개발 PC (현재 디렉토리)
- **실행**: Ubuntu 26.04 서버 `/opt/stock-backtest/`. SSH 접속 IP는 개발 PC 위치에 따라 다르다:
  - 사무실 LAN 안: `milmelmul@172.30.1.96` (사설 IP, 같은 네트워크에서만 유효)
  - 그 외 어디서든: `milmelmul@100.120.62.97` (Tailscale tailnet IP, `ytzinn@gmail.com` 계정. 2026-07 구성 —
    서버·개발 PC 둘 다 Tailscale 클라이언트 필요, `tailscale status`로 두 노드 확인 가능)
- **DB**: PostgreSQL 16, 포트 5433 (docker-compose.yml)
- **Python**: `/opt/stock-backtest/venv/bin/python` (cron에서 절대경로 사용)

## 반드시 지킬 규칙

### 코드 정합성 규칙 (영구 — 2026-07 감사 산출물)

> 2026-07 코드 정합성 감사(AUDIT_0*.md, `docs/audit/`로 이관)에서 확정된 영구 규칙.
> 백테스트 결과에 영향을 주는 코드를 수정할 때 반드시 지킨다.

- `backtest/data_access.py` 의 모든 조회 함수는 docstring 첫 줄에 **정확한 반환 계약**을
  명시한다. (예: `get_close_price`는 "종가"가 아니라 "as_of 이하 최신 거래일의 종가,
  상폐로 끊겨도 None 이 아님 — 상폐 판정에 쓰지 마라, is_delisted_at() 사용".)
- 조회·네트워크 실패 시 조용한 기본값(0, None, 빈 리스트)을 반환하지 않는다. 예외를 던진다.
  (`BenchmarkDataUnavailable`, `PriceDataUnavailable`.) 기본값이 필요하면 호출자가
  명시적으로 `allow_missing=True` 를 넘기게 한다.
- 계산했지만 소비되지 않는 파라미터를 남기지 않는다 (weight 미소비 사고 = CORR-ENGINE-001).
- 지표 산식(CAGR/Sharpe/MDD/turnover)은 `backtest/metrics.py` + `engine._calc_turnover`
  단일 정의. 복제 금지. CAGR 연수는 실제 캘린더 경과일수 기준. turnover = 0.5×Σ|Δw|.
- 상수(RF/RK/OMEGA/VB_CAP/DELISTING_HAIRCUT/거래비용)는 재선언 금지, `configs/constants.py`·
  `engine` 에서 **import 만**. 테스트도 마찬가지.
- 순회 순서에 의존하는 계산 금지. 불가피하면 정렬 키와 tie-break 를 명시한다
  (`pipeline._rank_key` = `(-upside_pct, ticker)`).
- 엔진은 `date.today()` 를 내부에서 호출하지 않는다. `run(rebalance_dates, valuation_date=...)`
  로 주입받는다. 공식 성과 지표는 **완결 구간(closed)만**으로 계산한다 (열린 구간은 실행일·
  가격 신선도에 종속되므로 참고 지표로만).
- 게이트/PIT 판정은 **최초 공시값(COALESCE(original_amount, amount)) 기준**이다. 정정
  반영값으로 판정하면 룩어헤드다. `amendment_from` 은 `is_amendment=TRUE` 공시에서만 산출한다.
- 테스트 2종을 절대 혼동하지 않는다:
    `tests/characterization/` 은 **기존 동작 기록** — 버그 수정 시 정당하게 깨진다.
      깨졌다고 자동 갱신 금지. baseline 재캡처는 사용자 승인 후 **별도 커밋**.
    `tests/oracle/` · `tests/integration/` 은 **옳음의 증명** — 깨지면 수정이 틀린 것이다.
- 백테스트 결과에 영향을 주는 코드를 수정하면 `pytest -m "not integration"` +
  `pytest -m integration` 전부 통과해야 한다. 통합 테스트 임시 PostgreSQL 은 포트 5434+
  (운영 5433 접속 금지).

### 코드
- Ubuntu 서버에서 실행되는 코드만 작성한다. Windows 전용(.bat, PowerShell 스크립트) 금지.
- cron 명령에 `python3` 직접 호출 금지 → `/opt/stock-backtest/venv/bin/python` 사용.
- DB 포트는 5433 (5432는 stock-analysis 전용, 혼용 금지).
- `stock-analysis/` 저장소와 코드·DB를 공유하지 않는다. import 금지.

### 코드 배포 규칙 (개발PC → 서버 동기화)
- **scp 직접 배포 절대 금지.** 코드는 항상 git을 통해서만 서버에 반영한다.
- **세션에서 파일을 수정했고 다른 주제로 넘어가거나 세션이 끝날 때, 사용자가 요청하지 않아도 아래 3단계를 자동 수행한다:**
  1. `git commit` (로컬)
  2. `git push origin master` (GitHub)
  3. `ssh -i "$env:USERPROFILE\.ssh\id_ed25519" milmelmul@172.30.1.96 "cd /opt/stock-backtest && git pull"` (서버)
- 긴급 핫픽스도 동일 순서. scp 우회 시 세 곳 상태가 갈라져 다음 세션에서 충돌 발생.
- **`[2026-08-30]` 위 3단계 자동 수행은 현재 보류 중이다** (감사 모드). 2026-08 내내
  `shadow/fs-div-fallback` 에서 로컬 커밋만 쌓았고, 승격은 사용자 지시로 한 번에 했다 —
  `master` 병합 `e19a889`, 기록 `experiments/runs/2026.08.30._PROMOTION.md`.
  **의도적 push 1회는 자동 push 재개가 아니다.** 자동 수행 복귀는 별도 사용자 판단이고,
  그때까지 3단계를 임의로 실행하지 마라.
- **`/opt` 는 그 승격을 아직 받지 않았다** (`ab41f7b` 고정). crontab 에 `git pull` 이
  없어 운영 반영은 자동이 아니며, 3단계는 사람이 실행한다. 반영은 수집 묶음이
  `/tmp/backtest_ingest.lock` 을 잡고 있는 동안을 피하라 (`flock -n -s` 로 확인).

### 데이터 정합성
- 백테스트 엔진의 모든 데이터 조회는 `available_from <= rebalance_date` 조건 필수 (룩어헤드 방지).
- `financials_pit` 기준: `fallback_used=TRUE`는 법정마감+5일, 항상 실제 공시일보다 늦음.
- **정정 PIT (2026-07 감사)**: `amendment_from > rebalance_date`면 원본값 사용. 원본이 소실된
  (`original_amount IS NULL`) 정정 계정은 노출 창에서 제외. `amendment_from`은 `is_amendment=TRUE`
  공시에서만 산출한다 (`MAX(rcept_dt) FILTER (WHERE is_amendment)`) — 재공시·중복접수를 정정으로
  오탐하지 마라 (PIT-AMEND-002).
- `universe_gate_pit` PASS 종목만 백테스트에 사용한다. 게이트 판정 입력은 **최초 공시값**
  (`COALESCE(original_amount, amount)`) · **CFS 우선** 이다 (`dq_gate._load_accounts`).
  단, `universe_gate_pit` PK에 시점 차원이 없어 정정 이후 시점에는 판정이 stale하다 —
  미해결 항목 CORR-GATE-003 (SPEC_06 §24 참조).
- `stock_listing_events` 기준으로 리밸런싱 기준일 상장 여부 판단 (stock_listing_history 사용 금지).
- **상폐 방어선은 HardFilter 가 아니라 게이트 로더에 있다** (`load_gate_passed_tickers`
  조건 3: `delisted_date <= rebalance_date` 인 종목 제외). HardFilter 의 `is_delisted_at`
  검사는 2차 방어일 뿐이다. 함의: **상폐 이벤트 피드가 멈추면 필터가 아니라 유니버스
  정의부터 오염된다.** `DQ Gate -> Hard Filter -> Stability -> Momentum` 에서 가장 상류가
  가장 취약하고, 여기가 뚫리면 하류 어떤 필터도 복구하지 못한다.
  (2026-05-07~08-20 피드 정지 때 실제로 상폐 종목이 #24 후보 4위로 올라왔다.
  진단 중 이 사실을 몰라 계측을 두 번 헛돌렸다 — HardFilter 만 무력화해 백필 이전
  상태를 복원하려 했으나 게이트가 이미 걸러 0건이 나왔다.)
- `stocks.listed_date` 백필됨(FDR **KRX-DESC** + listing_events, `ingest/backfill_listed_dates.py`).
  NULL 잔여분은 hard_filter가 가격 이력 최초일(`get_first_price_date`) 프록시로 상장기간 판정.

### Phase 순서
`docs/설계/SPEC_06_phases.md`의 Phase 순서를 반드시 준수한다.
Phase 0A 게이팅 통과 전 Phase 1 코드 작성 금지.

### 데이터 재현성 규칙 (DRIFT-INGEST-001, 2026-07-17)

> 2026-07-15 재실행 오염 사고에서 확정. 가격·시총 크론이 매일 전체 이력을 재작성해
> (수정주가 리베이스 + FDR 현재 주식수 소급) RIM 백테스트가 날마다 다른 결과를 냈다.
> 규명 경위는 `experiments/runs/2026.07.16._PBR_MOMENTUM_ABLATION.md` ⚠️ 정정 섹션 참조.

- ingest는 **증분이 기본**. 과거 행 재작성은 코드의 `REWRITE_REASONS` 경로(실행 시점 검사)로만 한다.
  price: `full`(`--full` 명시) · `adj_detected`(KRX 기준가 비율로 감지한 수정 이벤트, 해당 종목 과거 행 × 계수) ·
  `new_ticker` · `krx_official`(2026-09-14 이후 행 KRX 공식 값 교체 전용). 시총: `full` · `new_ticker` ·
  `rebuild_pit`(`--rebuild-from-snapshot`). 재무: `pit_reclassify`(2026-12-17 승인, 설계서
  `docs/설계/DESIGN_PIT_AB_fix_v1.md` §4). **새 경로 추가는 사용자 승인 필요.**
- `[2026-12-17]` 수정 이벤트 판정은 **같은 원천끼리만** 비교한다. 종전 pykrx 증분은 네이버 종가를 저장값과
  대조해 어긋나면 전체 재수집했고, 9/14 이후 네이버 종가가 바뀌자 매일 1,600~1,900종목이 전체 재작성됐다.
  이상 계수(병합·감자, 정지 뒤 재평가 등)는 자동 처리하지 않고 `price_hold` 로 보류한다 — 보류 종목의 가격 결측은
  상장폐지·거래정지가 아니다 (`status/data_freshness.json` 의 `price_holds`).
- `market_cap_history` 신규 행은 `krx_daily_snapshot`(KRX API 날짜별 LIST_SHRS·MKTCAP,
  PIT 정확) 유도가 1순위, FDR 현재 주식수 폴백은 `source='fdr_shares'`로 기록.
- **`[2026-12-17]` 수집과 백테스트·연구는 flock 으로 배타 실행한다** (종전 "KST 19:00~19:45 실행 금지"를 대체).
  수집 묶음 `ops/daily_ingest.sh` 는 `flock -x /tmp/backtest_ingest.lock` (대기 상한 3시간),
  백테스트·연구 실행은 실행 내내 `flock -s /tmp/backtest_ingest.lock` (대기 상한 2시간)을 잡는다.
  예: `flock -s -w 7200 /tmp/backtest_ingest.lock venv/bin/python -m backtest.run_ablation ...`
  프로세스가 죽으면 잠금은 자동 해제된다. 잠금 없이 돌린 실행 결과는 공식 수치로 쓰지 않는다.
- 문서·설계 결정에 인용하는 **공식 백테스트 수치는 실행 내내 `flock -s /tmp/backtest_ingest.lock` 을 잡은
  실행에서만** 뽑는다 (`[2026-12-17]` 종전 "crontab 주석 → 전체 재실행 → 원복"을 대체). 그 run 기록에
  `status/data_freshness.json` 사본과 실행 시점 테이블별 `MAX(updated_at)`(price_history·market_cap_history·
  krx_daily_ohlcv 의 `fetched_at`)을 함께 저장한다. 서로 다른 날짜의 실행 결과를 비교하지 않는다.
- `market_cap_ingest --rebuild-from-snapshot`(과거 전체 PIT 주식수 교체)은 RIM 입력이
  바뀌어 **백테스트 기준선이 변한다** — 사용자 승인 + 공식 수치 재발행과 함께만 실행.

### 실험 산출물 취급 (2026-07-20)
`experiments/`의 대용량 산출물 6개 파일군(holdings.json·daily_nav.csv·robustness gz/pools/draws·
xlsx, 9.38MB)은 **git 미추적**이다 — 지식베이스 인덱싱 한도 초과 때문. 원본은 서버,
사본은 각 개발 PC working tree(untracked). 세부 규칙·재생성·회수 절차는 `experiments/README.md`,
무결성 sha256은 `experiments/ARTIFACTS_MANIFEST.json`.
**다시 커밋하려고 `git add -f` 하지 마라. 로컬에서 `git clean -fdx` 금지(사본 유실).**

### 데이터 지평 — 수집 가능 최초 시점 (2026-08-19 실측)

> DART `fnlttSinglAcntAll` 이 제공하지 않는 구간이 있다. 이걸 어디에도 안 적어둬서
> 초기 3개 구간에서 안정성 규칙이 무력화된 것을 **2026-08-19 에 발견하기까지
> 아무도 몰랐다** — 저장소 최초 커밋(2026-05-07) 이후 줄곧이다.
> `[정정 2026-08-24]` 종전 서술은 "10개월간"이었으나 **검증되지 않은 수치**였다
> (저장소 수명이 그보다 짧다). 기간 대신 발견일을 적는다.

**DART 제공 범위** (2026-08-19 실측, `status=013`=데이터 없음):

| 축 | 최초 제공 | 성질 | 근거 |
|---|---|---|---|
| DART 사업보고서(FY, `11011`) | **2015** | 고정 | 2014 FY 는 4개사 전부 `013` |
| DART 반기·분기(`11012`·`11013`·`11014`) | **2016** | 고정 | 2015 는 CFS·OFS 모두 `013`, 2016 H1 은 172~187계정 정상 |
| **pykrx 가격** | **2014-02-14** | **움직인다** | 상폐 694종목 재수집(2026-08-22) 시 그 이전 416행이 반환되지 않음 |

⚠️ **세 번째 축은 시간이 갈수록 뒤에서 잘려나간다.** DART 지평은 고정이지만 pykrx 는
소스가 과거를 회수하는 중이다. 2026-08-22 재수집에서 DB 에는 있는 2014-02-14 이전
416행이 더 이상 조회되지 않았다 (종목별로 정확히 그 날짜에서 끊김). pykrx 는 한 번에
3,000행에서도 잘리므로 전체 이력을 한 번에 받으면 이 절단과 구분되지 않는다 —
**연도별 청크로 받아야 한다.**

**`price_history` 유효 시작일 = 2014-02-14 (pykrx 지평, `ingest.price_ingest.PRICE_VALID_FROM`).**
`[2026-12-17 사용자 승인]` 2014-01-02~02-13 은 활성 종목 1,582개 사가 KRX 상장 행은 있는데 가격 행이 없다(표본일 1,563개 사 거래).
채우지 않는다. 결측 검사(`ingest.data_freshness`)는 이 날짜 이전을 오류로 보지 않는다. 이 구간을 쓰는 지표(모멘텀 창 등)는
2014-02-14 부터 센다.

**거래일 달력 (`ingest.calendar_kr`) — `[2026-12-17]`**
- 기반: `exchange_calendars` XKRX + 보정 (`ANNUAL_HOLIDAYS` 매년 반복 규칙, `EXTRA_HOLIDAYS` 개별 휴장).
- 제헌절(07-17)은 공휴일법 개정(2026-01-29 국회 통과, 2026-02-03 국무회의 의결)으로 **2026년부터 매년 휴장** — 규칙으로 반영.
  `exchange_calendars` 4.13.4(2026-12-17 PyPI 최신)는 미반영. 업그레이드로 해결되면 보정을 지우지 말고 이중 반영 여부만 확인한다.
- 대체공휴일은 적용 여부가 해마다 공지로 정해지므로 **규칙으로 만들지 않는다.**
- **연 1회 절차 (매년 12월, KRX 가 다음 해 휴장일을 공지한 뒤):** ① KRX 공지 원문(open.krx.co.kr)의 다음 해 휴장일 목록을 받는다
  ② `sessions(다음 해 1/1, 12/31)` 과 대조해 달력에 없는 휴장일을 `EXTRA_HOLIDAYS` 에 근거(공지 일자·제목)와 함께 추가
  ③ 반대로 달력에는 휴장인데 공지에는 거래일인 날이 있으면 보고 ④ DECISIONS.md 에 기록. 제3자 정리 자료만으로는 넣지 않는다.
- 목록 밖 휴장이 생기면 일별 수집이 "거래일인데 KRX 0행"(`KrxDataNotReady`)으로 실패·알림한다 — 조용히 건너뛰지 않는다.
- 2027년: 공식 공지 원문 미확인(2026-12-17). 제3자 자료상 2027-07-19(제헌절 대체공휴일) 등 → 원문 확인 후 반영.

함의: **같은 코드로 같은 백테스트를 돌려도 몇 년 뒤 결과가 달라질 수 있다.**
초기 구간의 가격 이력이 소스에서 사라지면 그 구간의 유니버스·수익률이 바뀐다.
현재까지 확인된 영향은 0 이다(haircut 참조 행 694/694 일치, `close` 상이 0건) —
그러나 그것은 **오늘 기준**이지 항구적 보장이 아니다. 공식 수치를 재발행할 때는
가격 이력의 시작일이 이전 발행 때와 같은지 함께 확인하라.

**TTM 연쇄가 성립하는 최초 구간**: `TTM_y = FY_{y-1} − interim_{y-1} + interim_y` 라
H1 TTM 은 **직전 연도 H1** 을 요구한다. H1 2015 가 없으므로 **H1 2016 TTM 은 영구
산출 불가**이고, 정상 산출은 **H1 2017 TTM(=2017-08 앵커의 slot[0])부터**다.
BS 계정은 스냅샷 통과라 이 연쇄와 무관하게 살아있다.

**그 결과 무력화되는 규칙** (`experiments/analysis/2026.08.19._trade_halt_impact/
account_coverage_matrix.csv` 실측):

> `[정정 2026-08-24]` **아래 표의 R5·R6 열은 틀렸다.** 아래는 원 서술을 보존한 것이고,
> **맞는 것은 그 아래 「정정된 표」다.**
>
> 원인: 계정 커버리지를 "값 2개 이상" 기준으로 쟀는데, 그것은 전년 대비가 필요한
> R3·R4 에는 맞고 **당기 값만 필요한 R5·R6 에는 과도한 기준**이었다. 같은 지문을
> 보고 같은 원인이라고 읽은 것이다 (인계 문서 §4 가 이미 정정한 서술이나, 이 표는
> 그때 갱신되지 않아 2026-08-24 세션이 두 문서의 불일치를 다시 발견했다).
> **규칙별 판정가능 비율을 직접 봐야 한다** — 계정 커버리지에서 유추하지 마라.

| ~~앵커~~ | ~~실제 작동 규칙~~ | ~~무력화(전원 통과)~~ |
|---|---|---|
| ~~2016-04-05~~ | ~~R1·R2~~ | ~~R3·R4·R5·R6~~ |
| ~~2016-08-18~~ | ~~R1·R2~~ | ~~R3·R4·R5·R6~~ |
| ~~2017-08-18~~ | ~~R1·R2·R6~~ | ~~R3·R4·R5~~ |
| ~~2018-04-04 이후~~ | ~~전부~~ | ~~—~~ |

**정정된 표** (같은 산출물의 `구분 == '규칙'` 행 실측, 2026-08-24 재확인):

| 앵커 | R1 | R2 | R5 | R6 | 무력화(전원 통과) |
|---|---:|---:|---:|---:|---|
| 2016-04-05 | 99.47% | 80.78% | 96.02% | 95.95% | — |
| **2016-08-18** | 99.93% | 84.51% | **0%** | **0%** | **R5·R6** |
| 2017-04-05 | 99.93% | 80.74% | 96.45% | 96.94% | — |
| **2017-08-18** | 99.93% | 81.97% | 90.45% | 91.95% | — |
| 2018-04-04 이후 | ≥99.6% | ≥78.2% | ≥89.5% | ≥90.6% | — |

**R5·R6 가 무력한 구간은 `2016-08-18` 하나다** (H1 2016 TTM 영구 산출 불가).
R3·R4 는 채택안이 쓰지 않아 이 산출물에 행이 없다 — 그쪽 무력화 범위는 **미측정**이다.

**R5·R6 의 leave-one-out 기여는 20구간이 아니라 실질 19구간에서 나온 것이다**
(종전 "17구간"은 위 오류에서 파생된 수). **R3·R4 는 판정가능 비율을 아직 재지
않았으므로 실질 구간 수를 모른다** — "17"도 "19"도 근거가 없다.
R6·R5 기여를 인용할 때 이 각주를 함께 달아라.
GP/A 도 2016-08 구간 커버리지가 0% 라 그 구간 스크리너는 전 종목 동점(결측=최하위)으로
사실상 무작위다.

### 재수집 불가 자산 (2026-08-23 확정)

> 시총 재현성 대조에서 확정. **소스가 과거를 더 이상 주지 않는 데이터는 백업이 유일한 사본이다.**
> 이 절의 자산이 유실되면 그 구간의 백테스트는 영구히 재현 불가가 된다.

판정 기준: **오늘 소스에 다시 물어봤을 때 그 시점 값이 나오는가.** 안 나오면 등재한다.

| 자산 | 행수 | 왜 재수집 불가인가 | 백업 |
|---|---:|---|---|
| `krx_daily_snapshot` | 7,201,395 | KRX Open API 는 **그 날짜에 상장돼 있던 종목만** 준다. 신호일 재호출 시 과거 상폐분이 빠진다(2026-04 0건 → 2016-04 46건, 과거로 갈수록 증가). 현재 `market_cap_history` 의 96.91% 가 이 테이블 유도분이다 | `/opt/stock-backtest/backups/irrecoverable/krx_daily_snapshot_20260823.sql.gz` (119MB, `.sha256` 동봉, 복원 검증 완료) |
| `price_history` 의 2014-02-14 이전분 | — | pykrx 가 뒤에서 잘라내는 중. 2026-08-22 재수집에서 416행이 반환되지 않았다 (데이터 지평 절 참조) | 미백업 — **다음 세션 후보** |
| `price_history` 상폐종목분 | 694종목 | 위와 같은 이유. 사본으로 `price_history_recheck`(794,085행)가 섀도우에 있다 | 부분 (섀도우 전용) |
| `market_cap_history` 의 `fdr_shares` 행 | 229,702 (3.09%) | FDR 이 **현재** 주식수를 주므로 재수집하면 다른 값이 나온다. 값이 아니라 재현성이 없는 것 | 원본이 곧 사본 |

- **백업은 복원 검증까지 해야 백업이다.** 덤프를 실제로 별도 DB 에 복원해 행수·기간·
  `SUM(shares)`·`SUM(market_cap)` 을 대조하고, 한 행을 지워도 대조가 걸리는지(음성 대조)
  확인한 뒤에 완료로 친다. 2026-08-23 백업은 이 절차를 통과했다.
- 새 테이블을 만들 때 위 기준으로 자문하고, 해당하면 **여기에 추가하라.**
- `experiments/ARTIFACTS_MANIFEST.json` 과 혼동하지 마라. 그쪽은 재생성 가능한 산출물이다.

### 문서 정정 규칙 (2026-08-17)

> 계정 매핑 결함으로 공표 수치가 통째로 바뀌면서 확정. 낡은 수치가 산문에 박혀 있으면
> 다음 세션이 그대로 인용한다 (한 세션에 3번 발생).

**git 이 이미 전부 보존한다.** 그러니 판단 기준은 "기록을 남길까"가 아니라
**"본문 안에 남길까"** 다. 다음에 읽는 사람에게 필요한 것만 본문에 둔다.

- **수치는 본문에서 지운다.** git 에 있다. 남기면 인용 사고가 난다.
  대신 `[정정 YYYY-MM-DD]` 한 줄을 남기고 **수치를 되풀이하지 말고 `docs/CANONICAL.md` 를
  가리켜라** — 그래야 다음에 또 낡지 않는다.
- **기각된 가설과 사유는 본문에 남긴다.** git 이력에서는 찾을 수 없어, 지우면 몇 달 뒤
  같은 실험을 다시 돌린다. 기록처는 `docs/검토/REJECTED.md`.
- `experiments/runs/*.md` 는 **날짜 붙은 실행 기록이다. 수치를 절대 고쳐쓰지 않는다.**
  상단에 ⚠️ 정정 배너만 단다. 갈아끼우면 기록이 아니게 된다.
- `docs/설계/SPEC_*.md` 는 **살아있는 근거**다. 낡은 본문을 지우고 `[정정 날짜]` 로 대체한다.
- `docs/open_issues.yaml` 의 `summary` 에 **수치를 적지 마라** (파일 헤더 규칙).
  해소된 항목은 지운다.
- `docs/CANONICAL.md` · `docs/TAG_MATRIX.md` 는 생성물이다. 손대지 말고 생성기를 재실행한다.

## 주요 상수
```python
RF, RK = 0.0263, 0.0873  # backtest/configs/constants.py (rim.py, stability_filter.py가 import)
OMEGA  = 0.62             # 초과이익 지속성. V/B = 1 + (adjROE-r)/(1+r-OMEGA)
VB_CAP = 5.0              # V/B 상한 새니티 캡. FV = equity × clamp(V/B, 0, VB_CAP)
```

## 현재 데이터 소스 및 API 한계

**가격 원천 (`[2026-12-17]` 전환): KRX Open API 일별 OHLCV — 공식 정규장 종가**
- 일별 증분: `ingest.price_ingest` → `ingest.krx_ohlcv.fetch_day` (`stk_bydd_trd`·`ksq_bydd_trd`) →
  원본 `krx_daily_ohlcv`(비수정, 재작성 금지) + `krx_daily_snapshot` → 수정주가를 `price_history` 에 적재
- 수정계수 = 기준가(`TDD_CLSPRC − CMPPREVDD_PRC`) ÷ 전일 종가. 호가 단위 미만 차이는 이벤트 아님.
  2026-01~11 검증에서 누적 계수 × KRX 종가가 기존 수정주가와 2,406종목 중 2,404종목 0.5% 이내 일치
- 휴장 = XKRX 달력(`exchange_calendars`, `ingest.calendar_kr`). 거래일인데 0행이면 미게시로 보고 실패시킨다.
  당일 자료는 KST 21:00 에도 미게시(2026-12-17 실측) → 수집은 다음 날 아침, end = 직전 거래일 명시
- 대상 = `stocks.is_excluded = FALSE` (종전과 같은 범위)

**pykrx (`[2026-12-17]` 증분에서 퇴역)**
- `get_market_ohlcv_by_date(adjusted=True)` 는 네이버 차트에서 받는다. **2026-09-14 부터 종가가 KRX 공식 종가와
  다르다** (정규장 밖 거래가로 추정, KRX 당일 고가·저가 밖인 날 있음). 키움 ka10081 도 같은 값.
  2026-09-11 이전 이력은 KRX 공식 종가와 일치한다(재작성분 포함 100%).
- `price_ingest --full` 에만 남아 있다 — 실행하면 9/14 이후 구간이 다시 오염된다.
- `get_market_ohlcv(start, end, ticker)` → 시가총액 계산용 (`market_cap_ingest --full` 구경로)

**pykrx 불작동 함수 (사용 금지, KRX 2024 리뉴얼 이후):**

| 불작동 함수 | 증상 | 현재 대체 수단 |
|------------|------|--------------|
| `get_market_cap_by_date()` | 빈 DataFrame | pykrx `get_market_ohlcv()` × 주식수 근사 |
| `get_market_ticker_list()` | 빈 응답 | **KRX Open API** `stk_bydd_trd`/`ksq_bydd_trd` (연도별 정확한 스냅샷) |
| `get_market_sector_classifications()` | 빈 응답 | DB 수동 UPDATE |
| `get_index_ohlcv_by_date()` | KeyError('지수명') | `price_history` DISTINCT date |

**FDR 사용처 (일별 OHLCV는 pykrx 사용, FDR 아님)**
- 상폐 종목 주식수: `fdr.StockListing('KRX-DELISTING')` `ListingShares` 컬럼 (`supplement_delisted()`)
- KOSPI 벤치마크 지수: `fdr.DataReader('KS11')` (Naver Finance 라우트). `'KRX/INDEX/KOSPI'`는 Yahoo fallback → 500 에러

**KRX Open API** (`data-dbg.krx.co.kr`)
- **엔드포인트**: `https://data-dbg.krx.co.kr/svc/apis/sto/{api_id}`
- **인증**: HTTP 헤더 `AUTH_KEY: {키값}` — 서버 `.env`에 `KRX_API_KEY` 저장
- **구독된 API ID**:
  - `stk_bydd_trd` — KOSPI(유가증권) 일별 시세 (종목코드·종목명·시장구분·종가·상장주식수 등)
  - `ksq_bydd_trd` — KOSDAQ 일별 시세 (동일 필드)
  - KONEX(`knx_bydd_trd`)는 미구독 — 사용 금지
- **파라미터**: `basDd=YYYYMMDD` (거래일 기준)
- **응답**: `OutBlock_1` 배열, 주요 필드: `BAS_DD`, `ISU_CD`(6자리), `ISU_NM`, `MKT_NM`, `SECT_TP_NM`, `TDD_CLSPRC`, `LIST_SHRS`
- **용도**: 연말 영업일(`basDd`) 기준 상장 종목 스냅샷 → 연도별 유니버스 구성, `listed_date=NULL` 문제 해결
- **주의**: `ISU_CD`는 6자리 숫자 코드. 우선주·스팩·리츠 포함 → 필터링 필요 시 `ISU_NM`으로 구분

**DART API**
- 일일 한도: **약 36,000~40,000콜, 키 단위로 할당** (구 "10,000콜" 표기는 SPEC_02 §3-1
  자체 모순 수치였음 — 2026-05 FY+H1 실측 600종목/일×60콜=36,000콜/일과 2026-07-27
  Q1/Q3 재검증(123분간 ~40,000콜 소진)으로 정정, SPEC_02·SPEC_13 §5-2 참조)
- **`[정정 2026-07-28]` stock-analysis와 "API 키 공유 중"도 미검증 가정이었다.** 두
  프로젝트 `.env`의 `DART_API_KEY`를 직접 대조한 결과 **서로 다른 키**. stock-analysis
  키로 병렬 수집 시 쿼터 초과 없이 완주해, **쿼터가 사업자 계정이 아니라 키 단위로
  할당됨**을 실측 확인(SPEC_13 §10 M5 참조). 즉 stock-backtest·stock-analysis는 이미
  독립된 일일 쿼터를 각자 갖고 있다 — 상대방 실행 시간대를 피할 필요 없음.
- 에러 status `020` = 쿼터 초과 → `QuotaExceededError` 즉시 발생, retry 없이 배치 중단
- `fnlttSinglAcnt.json`(주요계정) 사용 금지 → CF 계정 제외됨. 반드시 `fnlttSinglAcntAll.json` 사용

## DB 스키마

### financials 테이블 컬럼
```
id, ticker, corp_code, year, report_type, fs_div, account_nm, amount, frmtrm_amount
```
- `year`: 회계연도 (int), `report_type`: 'FY'/'H1', `fs_div`: 'CFS'/'OFS'
- `bsns_year`, `reprt_code`, `period_div` 같은 컬럼은 존재하지 않음 — 헷갈리지 말 것

### account_nm suffix 규칙 (`_N`)
- `지배기업소유주지분_1`, `비지배지분_1` 등 `_숫자` suffix는 **당기/전기 구분이 아님**
- DART 응답에서 동일 account_nm이 중복 출현할 때 붙이는 **이름 충돌 fallback** (첫 번째=no suffix, 두 번째=`_1`, ...)
- `자본총계` 없이 `지배기업소유주지분_1`만 있다면 → DART API가 해당 연도에 `자본총계` 행을 반환하지 않은 것 (DART 데이터 한계, 코드 버그 아님)

## 서버 명령 실행 패턴

- **서버 SSH/SCP 명령은 반드시 PowerShell 툴로만 실행.** Bash 툴은 `$env:USERPROFILE` 구문을 인식 못 해 SSH 키 경로가 깨지고 `Host key verification failed`로 항상 실패한다.
- **SSH**: 항상 `-i "$env:USERPROFILE\.ssh\id_ed25519"` 포함. 생략 시 인증 실패.
- **접속 IP 선택**: 사무실 LAN 안이면 `172.30.1.96`, 그 외(원격) 이면 Tailscale IP `100.120.62.97` 사용.
  둘 다 안 붙으면 개발 PC의 Tailscale 클라이언트가 꺼져 있거나 로그아웃된 상태일 수 있음 — `tailscale status`로 확인.
- **psql 금지**: 서버 호스트 PATH에 psql 없음(Docker 내부 전용). DB 조회는 psycopg2 스크립트로.
- **멀티라인 Python**: PowerShell→SSH 직접 전달 시 따옴표 3중 충돌로 항상 실패.
  패턴: `$script=@'...'@ | Out-File "$env:TEMP\t.py"` → `scp -i ... t.py :.ingest_work/t.py` →
  `ssh ... "venv/bin/python -I ~/.ingest_work/t.py"`
- **`[2026-12-17]` 서버 임시 스크립트는 `python -I` 로, 작업 디렉터리는 `/tmp` 대신 `~/.ingest_work`.**
  스크립트가 있는 폴더가 `sys.path` 맨 앞에 들어가 같은 폴더의 `.py` 가 라이브러리를 가로챈다 —
  `/tmp/inspect2.py` 가 `inspect2` import 를, `~/.ingest_work/six.py` 가 `six` 를 가로챈 일이 실제로 있었다.
  `-I` 는 그 폴더와 환경변수 경로를 빼므로 저장소 모듈이 필요하면 스크립트 안에서
  `sys.path.insert(0, '/opt/stock-backtest')` 를 명시한다. 파일 이름을 라이브러리 이름(six·inspect·json 등)으로 짓지 마라.
  셸 스크립트도 `/tmp` 에 두지 않는다 (`~/.ingest_work/*.sh`).
- **백그라운드 모듈**: `nohup python -m X` 단독 실행 시 ModuleNotFoundError.
  패턴: `ssh -i "..." user@host "cd /opt/stock-backtest && nohup venv/bin/python -m ingest.X >> /opt/stock-backtest/logs/X.log 2>&1 &"` (double quotes, 절대경로 필수)
- **현황 확인 순서**: ① `GET http://172.30.1.96:8501/health` (JSON) → ② SSH `dashboard/status/health.json` → ③ psycopg2 직접 쿼리. 신규 스크립트 작성은 마지막 수단.


