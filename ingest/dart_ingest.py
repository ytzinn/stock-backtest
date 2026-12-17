"""
DART 재무제표 + 공시 목록 수집.

실행:
    python -m ingest.dart_ingest                  # 전체 수집 (14일+ 분산 실행)
    python -m ingest.dart_ingest --skip-if-done   # 오늘 이미 수집된 종목 건너뜀
    python -m ingest.dart_ingest --ticker 005930  # 단일 종목 테스트
"""
import argparse
import io
import logging
import os
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime
from typing import NamedTuple, Optional

import requests
from dotenv import load_dotenv
from tenacity import retry, retry_if_not_exception_type, stop_after_attempt, wait_exponential

from ingest.connection import db_conn
from ingest.logging_config import configure_logging
from ingest.xbrl_mapper import XBRL_TO_ACCOUNT

load_dotenv()
configure_logging('dart.log')
log = logging.getLogger(__name__)

DART_BASE = 'https://opendart.fss.or.kr/api'


class QuotaExceededError(RuntimeError):
    """DART API 일일 쿼터 초과 (status 020). 재시도 없이 즉시 배치 중단."""

REPRT_CODE = {
    'FY': '11011',
    'H1': '11012',  # 반기보고서
    'Q1': '11013',  # 1분기보고서
    'Q3': '11014',
}

# 명시적 요청(only_reports) 없을 때의 기본 수집 범위. Q1/Q3는 _get_valid_collection_targets가
# 유효 대상으로 잡더라도 여기 없으면 수집하지 않는다 — 코드 배포만으로 조용히 쿼터 소모가
# 2배로 늘어나는 것을 막는 안전장치(SPEC_13 §10 M5, Q-A 실제 착수는 별도 명시 요청 필요).
DEFAULT_REPORTS = ('FY', 'H1')

# 표준 계정명 매핑 — DART account_nm → 내부 표준명
# 순서가 중요: 더 구체적인 패턴을 먼저 배치
ACCOUNT_ALIASES: dict[str, list[str]] = {
    '매출액':           ['매출액', '수익(매출액)', '영업수익', '매출', '순매출액'],
    '매출총이익':       ['매출총이익', '매출이익'],
    '영업이익':         ['영업이익', '영업이익(손실)', '영업손익'],
    # 여기에 `반기순이익`·`연결당기순이익(손실)` 을 **일부러 넣지 않는다.**
    # 한글 표기는 보고서 종류마다 달라지고(사업=당기/반기=반기/분기=분기) 서식마다도
    # 흔들려서, 별칭을 늘리는 방식은 새 표기가 나올 때마다 조용히 계정을 잃는다.
    # 실제로 그렇게 10년을 잃었다 — H1 당기순이익 확보율 2016년 94.4% → 2026년 66.7%.
    # 표기 축을 쫓는 대신 `standardize_by_account_id()` 가 XBRL 태그로 잡는다.
    '당기순이익':       ['당기순이익', '당기순이익(손실)', '분기순이익',
                        '분기순이익(손실)', '연결당기순이익'],
    '자본총계':             ['자본총계', '자본합계', '자본', '자본계', '자본의총계', '반기말자본', '반기말'],
    '지배기업소유주지분':   ['지배기업소유주지분', '지배기업소유주지분합계',
                             '지배기업소유주에게귀속되는자본합계', '지배주주지분'],
    '자산총계':             ['자산총계', '자산합계', '자산', '자산계'],
    '부채총계':         ['부채총계', '부채합계', '총부채', '부채', '부채계'],
    '유동자산':         ['유동자산'],
    '유동부채':         ['유동부채'],
    '영업활동현금흐름': ['영업활동현금흐름', '영업활동으로인한현금흐름',
                        '영업활동현금흐름합계'],
    '투자활동현금흐름': ['투자활동현금흐름', '투자활동으로인한현금흐름'],
    '재무활동현금흐름': ['재무활동현금흐름', '재무활동으로인한현금흐름'],
    '배당금지급':       ['배당금지급', '배당금의지급', '현금배당금지급'],
    '단기차입금':       ['단기차입금'],
    '유동성장기부채':   ['유동성장기부채', '유동성장기차입금', '유동성사채'],
    '장기차입금':       ['장기차입금'],
    '사채':             ['사채', '장기사채'],
}

# 각 계정의 허용 sj_nm 집합. 포괄손익계산서·자본변동표 등 오염 출처를 명시적으로 차단한다.
# fnlttSinglAcntAll은 동일 계정명을 여러 재무제표에 걸쳐 반환하므로 정확한 집합 매칭 사용.
_SJ_BS  = frozenset({'재무상태표', '연결재무상태표'})
_SJ_IS  = frozenset({'손익계산서', '연결손익계산서',
                     '포괄손익계산서', '연결포괄손익계산서'})
_SJ_CF  = frozenset({'현금흐름표', '연결현금흐름표'})

_CANONICAL_SJ: dict[str, frozenset] = {
    '매출액':             _SJ_IS,
    '매출총이익':         _SJ_IS,
    '영업이익':           _SJ_IS,
    '당기순이익':         _SJ_IS,
    '자산총계':           _SJ_BS,
    '부채총계':           _SJ_BS,
    '자본총계':           _SJ_BS,
    '지배기업소유주지분': _SJ_BS,
    '유동자산':           _SJ_BS,
    '유동부채':           _SJ_BS,
    '단기차입금':         _SJ_BS,
    '유동성장기부채':     _SJ_BS,
    '장기차입금':         _SJ_BS,
    '사채':               _SJ_BS,
    '영업활동현금흐름':   _SJ_CF,
    '투자활동현금흐름':   _SJ_CF,
    '재무활동현금흐름':   _SJ_CF,
    '배당금지급':         _SJ_CF,
}

# 역방향 조회 테이블: raw name → standard name
_RAW_TO_STD: dict[str, str] = {}
for std, aliases in ACCOUNT_ALIASES.items():
    for alias in aliases:
        _RAW_TO_STD[alias.replace(' ', '')] = std

# 재무상태표 계정 집합 — H1 시 frmtrm이 전기 FY말 잔액을 가리킴 (IS/CF는 전기 동기간)
_BS_ACCOUNTS: frozenset = frozenset(
    k for k, v in _CANONICAL_SJ.items() if v is _SJ_BS
)


def standardize_account(raw_nm: str) -> Optional[str]:
    """DART 계정명 → 표준명. 매핑 없으면 None."""
    return _RAW_TO_STD.get(raw_nm.replace(' ', ''))


def standardize_by_account_id(account_id: str) -> Optional[str]:
    """XBRL 태그 ID → 표준명. 매핑 없으면 None.

    `fnlttSinglAcntAll` 응답의 `account_id` 는 IFRS 택소노미 ID 다
    (`ifrs-full_ProfitLoss`, `dart_ShortTermBorrowings` …). 우리는 이 필드를 받아놓고
    여태 버렸다 — 그래서 한글 표기가 흔들릴 때마다 계정을 통째로 잃었다.

    한글 이름은 보고서 종류마다 달라진다: 사업보고서 `당기순이익`, 반기보고서
    `반기순이익`, 분기보고서 `분기순이익`. 별칭에 `반기순이익` 이 없어서 H1 당기순이익
    확보율이 2016년 94.4% → 2026년 66.7% 로 흘러내렸고, TTM(FY−H1+H1)이 H1 값 두 개를
    요구하는 탓에 R6 가 실제로 계산된 종목은 57% 뿐이었다. 계정이 없으면
    stability_filter 의 R6 조건문은 건너뛰어지고 그 종목은 **자동 통과**한다.

    XBRL ID 는 그 셋을 모두 `ifrs-full_ProfitLoss` 하나로 준다. 2026 반기 110종목
    실측: 당기순이익 68.2% → 100.0%, 매출액 64.5% → 97.3%.

    매핑표는 `xbrl_mapper.XBRL_TO_ACCOUNT` 단일 정의를 쓴다(복제 금지). 다만 그 표에
    차입금 계열이 없어서 **한글 이름을 대체하지 않고 보완만 한다** — 순서는 호출부에서
    `standardize_account()` 우선이다.
    """
    if not account_id:
        return None
    aid = account_id.strip()
    if not aid or aid.startswith('-'):        # '-표준계정코드 미사용-'
        return None
    local = aid.split('_', 1)[1] if '_' in aid else aid
    return XBRL_TO_ACCOUNT.get(local)


# ── DART API ───────────────────────────────────────────────────────────────────

class DartAPI:
    def __init__(self):
        self.api_key = os.getenv('DART_API_KEY', '')
        if not self.api_key:
            raise RuntimeError('DART_API_KEY 환경변수 없음')
        self.session = requests.Session()

    @retry(stop=stop_after_attempt(5),
           wait=wait_exponential(multiplier=1, min=2, max=20),
           retry=retry_if_not_exception_type(QuotaExceededError))
    def _get(self, endpoint: str, params: dict) -> dict:
        params['crtfc_key'] = self.api_key
        resp = self.session.get(f'{DART_BASE}/{endpoint}', params=params, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        if data.get('status') == '020':
            raise QuotaExceededError('DART 일일 쿼터 초과 (020)')
        if data.get('status') not in ('000', '013'):
            raise RuntimeError(f"DART API 오류: {data.get('status')} {data.get('message')}")
        return data

    def get_financial_statement(self, corp_code: str, year: int,
                                 reprt_code: str, fs_div: str) -> list[dict]:
        """단일 회사 재무제표 전체 계정 조회. status 013(없음)이면 빈 리스트.

        fnlttSinglAcntAll: 현금흐름표 포함 전체 계정 반환.
        fnlttSinglAcnt(구): 주요계정만 — 현금흐름표 계정 제외됨.
        """
        try:
            data = self._get('fnlttSinglAcntAll.json', {
                'corp_code': corp_code,
                'bsns_year': str(year),
                'reprt_code': reprt_code,
                'fs_div': fs_div,
            })
        except RuntimeError as e:
            if '013' in str(e):
                return []
            raise
        return data.get('list', [])

    def get_disclosures(self, corp_code: str, year: int) -> list[dict]:
        """공시 목록 조회 (rcept_dt 확보용)."""
        # pblntf_ty: A=사업보고서 계열
        pblntf_type_map = {'11011': 'A', '11013': 'A', '11012': 'A', '11014': 'A'}
        try:
            data = self._get('list.json', {
                'corp_code':  corp_code,
                'bgn_de':     f'{year}0101',
                'end_de':     f'{year + 1}0630',
                'pblntf_ty':  'A',
                'page_count': 40,
            })
        except RuntimeError:
            return []
        return data.get('list', [])

    def download_corp_codes(self) -> dict[str, str]:
        """
        DART 법인코드 다운로드 (ZIP XML).
        반환: {stock_code(ticker): corp_code}  — 상장법인만 포함 (stock_code 비어있는 항목 제외)
        """
        resp = self.session.get(
            f'{DART_BASE}/corpCode.xml',
            params={'crtfc_key': self.api_key},
            timeout=60,
        )
        resp.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            xml_name = zf.namelist()[0]
            xml_bytes = zf.read(xml_name)
        root = ET.fromstring(xml_bytes)
        result = {}
        for item in root.findall('list'):
            corp_code  = (item.findtext('corp_code')  or '').strip()
            stock_code = (item.findtext('stock_code') or '').strip()
            if corp_code and stock_code:          # 상장법인만 (비상장은 stock_code 없음)
                result[stock_code] = corp_code
        log.info(f'상장법인 ticker→corp_code 매핑 {len(result)}개 다운로드')
        return result


# ── corp_code 매핑 ─────────────────────────────────────────────────────────────

def init_corp_codes(dart: DartAPI) -> None:
    """DART 법인코드 + 결산월을 stocks 테이블에 매핑 (ticker 기준 정확 매칭)."""
    try:
        ticker_to_corp = dart.download_corp_codes()  # {stock_code(ticker): corp_code}
    except Exception as e:
        # ZIP 다운로드 실패 시 경고 후 계속 (기존 DB 매핑 유지, 신규 종목만 누락)
        log.warning(f'corp_code ZIP 다운로드 실패 — 기존 매핑 유지하고 진행: {e}')
        ticker_to_corp = {}

    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT ticker FROM stocks WHERE corp_code IS NULL")
        rows = cur.fetchall()
        matched = 0
        for (ticker,) in rows:
            code = ticker_to_corp.get(ticker)
            if code:
                cur.execute(
                    "UPDATE stocks SET corp_code = %s WHERE ticker = %s",
                    (code, ticker),
                )
                matched += 1
            else:
                log.debug(f'{ticker}: DART corp_code 없음 (비상장 or 상폐)')
        log.info(f'법인코드 매핑: {matched}/{len(rows)}개 매칭')

        # 결산월(fscl_month) 수집 — corp_code 있는 종목 전체 대상
        cur.execute("SELECT ticker, corp_code FROM stocks WHERE corp_code IS NOT NULL AND fscl_month IS NULL")
        fscl_rows = cur.fetchall()
        fscl_updated = 0
        for ticker, corp_code in fscl_rows:
            try:
                resp = dart.session.get(
                    f'{DART_BASE}/company.json',
                    params={'crtfc_key': dart.api_key, 'corp_code': corp_code},
                    timeout=10,
                )
                data = resp.json()
                fscl_month_str = (data.get('acc_mt') or '').strip()
                if fscl_month_str.isdigit():
                    cur.execute(
                        "UPDATE stocks SET fscl_month = %s WHERE ticker = %s",
                        (int(fscl_month_str), ticker),
                    )
                    fscl_updated += 1
                time.sleep(0.05)
            except Exception as e:
                log.debug(f'{ticker} fscl_month 조회 실패: {e}')
        log.info(f'결산월 수집: {fscl_updated}/{len(fscl_rows)}개 완료')


# ── 수집 핵심 로직 ─────────────────────────────────────────────────────────────

def _upsert_financials(cur, ticker: str, corp_code: str, year: int,
                        report_type: str, fs_div: str, items: list[dict]) -> int:
    """재무제표 항목 → financials 테이블 upsert. 반환: 저장 행 수."""
    saved = 0
    _jibae_idx = 0      # BS '지배' 키워드 fallback 카운터
    _nci_idx   = 0      # BS '비지배' 키워드 fallback 카운터
    for item in items:
        raw_nm = (item.get('account_nm') or '').strip()
        sj_nm  = (item.get('sj_nm') or '').replace(' ', '')
        acct_id = (item.get('account_id') or '').strip()
        # 한글 이름 우선 — 지금 맞게 잡히는 건 비트 단위로 보존한다.
        # 못 잡을 때만 XBRL 태그 ID 로 보완한다 (표기 흔들림에 면역).
        std_nm = standardize_account(raw_nm) or standardize_by_account_id(acct_id)
        if std_nm is None:
            cleaned = raw_nm.replace(' ', '')
            if sj_nm in _SJ_BS:
                if '비지배' in cleaned and '부채' not in cleaned:
                    _nci_idx += 1
                    std_nm = f'비지배지분_{_nci_idx}'
                elif '지배' in cleaned and '부채' not in cleaned:
                    _jibae_idx += 1
                    std_nm = f'지배기업소유주지분_{_jibae_idx}'
                else:
                    # alias 미등록 BS 계정 — 합계성 계정 포함 시 로깅 (alias 보강용)
                    # '차입'·'사채' 를 넣은 이유: 종전 키워드가 자본/자산/부채뿐이라
                    # `유동성 금융기관 차입금(사채 제외)` 처럼 셋 중 어느 글자도 없는
                    # 이름이 로그에 안 남았다. R2 는 계정 부재를 무차입으로 읽으므로
                    # 이 사각지대가 곧 조용한 통과였다.
                    if any(kw in cleaned for kw in ('자본', '자산', '부채', '차입', '사채')):
                        log.info(
                            f'ALIAS_MISS_BS {ticker} {year} {report_type} '
                            f'fs_div={fs_div} raw="{raw_nm}"'
                        )
                    continue
            else:
                # 손익계산서·현금흐름표 미매핑 계정.
                # 여기가 **여태 아무 기록도 안 남기던 사각지대**였다 — 위 BS 분기는
                # 'alias 보강용' 이라고 목적까지 적어두고 로깅했는데, IS/CF 는 그냥
                # continue 였다. 그래서 `반기순이익` 이 **10년치 데이터(2016~2026)에
                # 걸쳐** 조용히 버려지는 동안
                # 로그에 단서가 한 줄도 없었고, 2026-05 의 dart_ni_repair 는 증상(빈 행)만
                # 반복해서 기웠다. 감지 장치가 없으면 같은 사고가 다른 계정에서 되풀이된다.
                if sj_nm in _SJ_IS or sj_nm in _SJ_CF:
                    if any(kw in cleaned for kw in
                           ('순이익', '순손실', '매출', '영업이익', '영업손실',
                            '영업활동', '투자활동', '재무활동')):
                        log.info(
                            f'ALIAS_MISS_ISCF {ticker} {year} {report_type} '
                            f'fs_div={fs_div} sj={sj_nm} raw="{raw_nm}" id="{acct_id}"'
                        )
                continue

        allowed_sj = _CANONICAL_SJ.get(std_nm)
        if allowed_sj:
            if sj_nm not in allowed_sj:
                continue

        # H1/Q1/Q3 IS·CF 계정은 YTD 누계(thstrm_add_amount) 우선, BS 계정은 thstrm_amount 그대로
        # 키워드 fallback(_N 형태)은 _BS_ACCOUNTS 미등록이므로 sj_nm으로 BS 여부 판단
        is_bs = (std_nm in _BS_ACCOUNTS) or (sj_nm in _SJ_BS)
        amount = None
        if report_type in ('H1', 'Q1', 'Q3') and not is_bs:
            add_str = item.get('thstrm_add_amount', '') or ''
            try:
                amount = float(add_str.replace(',', ''))
            except (ValueError, AttributeError):
                pass

        if amount is None:
            amount_str = item.get('thstrm_amount', '') or ''
            try:
                amount = float(amount_str.replace(',', ''))
            except (ValueError, AttributeError):
                log.debug(f'{ticker} {year} {report_type} {std_nm}: thstrm 파싱 실패')

        frmtrm_str = item.get('frmtrm_amount', '') or ''
        try:
            frmtrm_amount = float(frmtrm_str.replace(',', ''))
        except (ValueError, AttributeError):
            frmtrm_amount = None

        cur.execute(
            """
            INSERT INTO financials (ticker, corp_code, year, report_type, fs_div, account_nm, amount, frmtrm_amount)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (ticker, year, report_type, fs_div, account_nm) DO UPDATE SET
                amount = EXCLUDED.amount,
                frmtrm_amount = EXCLUDED.frmtrm_amount
            """,
            (ticker, corp_code, year, report_type, fs_div, std_nm, amount, frmtrm_amount),
        )
        saved += 1
    return saved


def _deduplicate_equity_variants(cur, ticker: str, year: int,
                                  report_type: str, fs_div: str) -> None:
    """upsert 직후 지배/비지배 suffix 중복 행 정리 (B전략).

    자본총계 = 지배_X + 비지배_Y 를 만족하는 단일 쌍을 찾아 나머지 삭제.
    단계: ① None 값 행 제거 → ② 단일 쌍 탐색 → ③ 동일 값 중복 제거.
    해결 안 되는 경우(지배 완전 누락 등)는 손대지 않는다.
    """
    cur.execute(
        """
        SELECT id, account_nm, amount FROM financials
        WHERE ticker=%s AND year=%s AND report_type=%s AND fs_div=%s
          AND (account_nm = '자본총계'
               OR account_nm LIKE '지배기업소유주지분%%'
               OR account_nm LIKE '비지배지분%%')
        """,
        (ticker, year, report_type, fs_div),
    )
    rows = cur.fetchall()

    capital = None
    jibae: dict[str, tuple[int, float | None]] = {}
    biji:  dict[str, tuple[int, float | None]] = {}
    for row_id, acct, amount in rows:
        val = float(amount) if amount is not None else None
        if acct == '자본총계':
            capital = val
        elif acct.startswith('지배기업소유주지분'):
            jibae[acct] = (row_id, val)
        elif acct.startswith('비지배지분'):
            biji[acct] = (row_id, val)

    if capital is None or (len(jibae) <= 1 and len(biji) <= 1):
        return

    to_delete: list[int] = []

    # ① None 값 행 제거
    jibae_valid = {k: (rid, v) for k, (rid, v) in jibae.items() if v is not None}
    biji_valid  = {k: (rid, v) for k, (rid, v) in biji.items()  if v is not None}
    to_delete += [rid for k, (rid, v) in jibae.items() if v is None]
    to_delete += [rid for k, (rid, v) in biji.items()  if v is None]

    if len(jibae_valid) <= 1 and len(biji_valid) <= 1:
        if to_delete:
            cur.execute('DELETE FROM financials WHERE id = ANY(%s)', (to_delete,))
            log.debug(f'{ticker} {year} {report_type}: None 지배/비지배 {len(to_delete)}행 삭제')
        return

    tol = max(1.0, abs(capital) * 0.001)
    best_j: str | None = None
    best_b: str | None = None

    # ② 단일 쌍 B전략
    if jibae_valid and biji_valid:
        for jk, (_, jv) in jibae_valid.items():
            for bk, (_, bv) in biji_valid.items():
                if abs((jv + bv) - capital) <= tol:
                    best_j, best_b = jk, bk
                    break
            if best_j:
                break
    elif jibae_valid and not biji_valid:
        for jk, (_, jv) in jibae_valid.items():
            if abs(jv - capital) <= tol:
                best_j = jk
                break

    if best_j is not None:
        to_delete += [rid for k, (rid, _) in jibae_valid.items() if k != best_j]
        to_delete += [rid for k, (rid, _) in biji_valid.items()  if k != best_b]
    else:
        # ③ 동일 값 중복 제거 (방정식 미해결 시 fallback)
        seen: set[float] = set()
        for k, (rid, val) in jibae_valid.items():
            if val in seen:
                to_delete.append(rid)
            else:
                seen.add(val)
        seen = set()
        for k, (rid, val) in biji_valid.items():
            if val in seen:
                to_delete.append(rid)
            else:
                seen.add(val)

    if to_delete:
        cur.execute('DELETE FROM financials WHERE id = ANY(%s)', (to_delete,))
        log.debug(
            f'{ticker} {year} {report_type} {fs_div}: '
            f'지배/비지배 중복 {len(to_delete)}행 삭제 (B전략)'
        )


def _check_bs_integrity(cur, ticker: str, year: int,
                         report_type: str, fs_div: str) -> None:
    """upsert 직후 두 가지 BS 항등식 검증. 1% 초과 오차 시 WARNING 로그.
    ① 자산 = 부채 + 자본
    ② 자본 = 지배기업소유주지분 + 비지배지분  (두 항목이 모두 있을 때만)
    """
    cur.execute(
        """
        SELECT account_nm, amount FROM financials
        WHERE ticker=%s AND year=%s AND report_type=%s AND fs_div=%s
          AND (account_nm IN ('자산총계','부채총계','자본총계','지배기업소유주지분')
               OR account_nm LIKE '지배기업소유주지분_%%'
               OR account_nm LIKE '비지배지분%%')
        """,
        (ticker, year, report_type, fs_div),
    )
    row = {r[0]: float(r[1]) for r in cur.fetchall() if r[1] is not None}
    assets = row.get('자산총계')
    liab   = row.get('부채총계')
    equity = row.get('자본총계')

    # ① 자산 = 부채 + 자본
    if assets and liab is not None and equity is not None and assets != 0:
        err = abs(assets - liab - equity) / abs(assets)
        if err > 0.01:
            log.warning(
                f'BS_INTEGRITY {ticker} {year} {report_type} {fs_div}: '
                f'자산≠부채+자본 오차 {err:.1%} '
                f'(자산={assets:.0f} 부채={liab:.0f} 자본={equity:.0f})'
            )

    # ② 자본 = 지배기업소유주지분 + 비지배지분
    # 모든 (지배_X, 비지배_Y) 조합 중 하나라도 1% 이내이면 PASS
    ctrl_vals = (
        ([row['지배기업소유주지분']] if '지배기업소유주지분' in row else [])
        + [v for k, v in row.items() if k.startswith('지배기업소유주지분_')]
    )
    nci_vals = [v for k, v in row.items() if k.startswith('비지배지분')]
    if equity is not None and equity != 0 and ctrl_vals and nci_vals:
        matched = any(
            abs(equity - cv - nv) / abs(equity) <= 0.01
            for cv in ctrl_vals for nv in nci_vals
        )
        if not matched:
            log.warning(
                f'EQUITY_SPLIT {ticker} {year} {report_type} {fs_div}: '
                f'자본≠지배+비지배 오차 — 모든 suffix 조합 불일치 '
                f'(자본={equity:.0f} 지배후보={len(ctrl_vals)}개 비지배후보={len(nci_vals)}개)'
            )


def _check_frmtrm_consistency(cur, ticker: str, year: int,
                               report_type: str, fs_div: str) -> None:
    """frmtrm_amount vs 전년도 저장 amount 교차검증.
    재무상태표·손익계산서·현금흐름표 전 계정 대상.
    1% 초과 불일치 시 FRMTRM_MISMATCH 경고 로그.
    H1 재무상태표 계정: frmtrm = FY 전년말 잔액 기준으로 비교.
    H1 손익/현금흐름 계정: frmtrm = H1 전년 동기 기준으로 비교.
    """
    cur.execute(
        """
        SELECT account_nm, frmtrm_amount
        FROM financials
        WHERE ticker=%s AND year=%s AND report_type=%s AND fs_div=%s
          AND frmtrm_amount IS NOT NULL
        """,
        (ticker, year, report_type, fs_div),
    )
    rows = cur.fetchall()
    if not rows:
        return

    prev_year = year - 1
    for account_nm, frmtrm_val in rows:
        frmtrm_float = float(frmtrm_val)
        is_bs_acct = (account_nm in _BS_ACCOUNTS
                      or account_nm.startswith('지배기업소유주지분_')
                      or account_nm.startswith('비지배지분_'))
        prev_rpt = 'FY' if (report_type == 'H1' and is_bs_acct) else report_type

        cur.execute(
            """
            SELECT amount FROM financials
            WHERE ticker=%s AND year=%s AND report_type=%s AND fs_div=%s AND account_nm=%s
            """,
            (ticker, prev_year, prev_rpt, fs_div, account_nm),
        )
        row = cur.fetchone()
        if row is None or row[0] is None:
            continue

        prev_amount = float(row[0])
        if prev_amount == 0:
            continue

        diff = abs(frmtrm_float - prev_amount) / abs(prev_amount)
        if diff > 0.10:
            log.warning(
                f'FRMTRM_MISMATCH {ticker} {year} {report_type} {fs_div} {account_nm}: '
                f'frmtrm={frmtrm_float:,.0f} vs {prev_year}/{prev_rpt}={prev_amount:,.0f} '
                f'(차이 {diff:.1%})'
            )
        elif diff > 0.01:
            log.debug(
                f'FRMTRM_MINOR {ticker} {year} {report_type} {fs_div} {account_nm}: '
                f'차이 {diff:.1%} (재작성 가능성)'
            )


# 정정 표시 접두 (2026-12-17 사용자 승인, 설계서 v1 §3.1·부록 A.2).
#   [기재정정]·[첨부정정] → 정정 (is_amendment=TRUE)
#   [첨부추가]           → 정정 아님. 접수번호가 원본 보고서 자체이고 같은 기간 앞선 공시가 없다
#                          (DB 2017년 이후 381건 중 378건, DART 목록 24건 전부).
AMENDMENT_PREFIXES = frozenset({'기재정정', '첨부정정'})
NON_AMENDMENT_PREFIXES = frozenset({'첨부추가'})

_PERIOD_RE = re.compile(r'\((\d{4})\.(\d{2})\)')
_PREFIX_RE = re.compile(r'^\s*\[([^\]]+)\]')


class DisclosureClass(NamedTuple):
    """공시 보고서명 분류 결과.

    report_type   : 'FY'|'H1'|'Q1'|'Q3'|None
    period_year   : 보고서명 `(YYYY.MM)` 의 연도 (파싱 실패 시 None)
    period_month  : 보고서명 `(YYYY.MM)` 의 월 (파싱 실패 시 None)
    is_amendment  : 접두가 [기재정정]·[첨부정정] 이면 True ([첨부추가] 는 False)
    amend_kind    : 접두 문자열 ('기재정정'·'첨부정정'·'첨부추가'·기타) 또는 None
    is_extension  : 제출기한 연장신고서 — 재무제표가 없는 공시. 기간 키의 공개일
                    (available_from)·정정일(amendment_from) 산출에서 빼야 한다
    """
    report_type: Optional[str]
    period_year: Optional[int]
    period_month: Optional[int]
    is_amendment: bool
    amend_kind: Optional[str]
    is_extension: bool


def _classify_disclosure(report_nm: str, rcept_date) -> DisclosureClass:
    """공시 report_nm → DisclosureClass.

    PIT-A (2026-12-17, 설계서 v1 §3.1): 4개 보고서 모두 보고서명 `(YYYY.MM)` 기간을 우선한다.
    종전에는 사업·반기보고서의 연도를 **접수월에서 역산**했다(FY: 1~6월 접수 → 전년).
    그래서 몇 해 뒤에 낸 `[기재정정]사업보고서 (2020.12)` 가 접수 연도 키(2024)로 들어가
    원래 기간 키의 정정 보호에서 빠졌다 — 진단 A-2 오염의 직접 원인.

    VERIFY-INGEST-001 (2026-07-27): 분기보고서 report_nm 은 Q1·Q3 모두 "분기보고서 (YYYY.MM)"
    이고 괄호 안 대상월로만 구분된다. 대상월 .03→Q1, .09→Q3 (12월 결산 가정). 그 밖의 월
    (비12월 결산)이거나 파싱 실패면 접수일 구간 fallback (Q1=4~8월, Q3=10~익2월).
    """
    nm = report_nm or ''
    m = _PREFIX_RE.match(nm)
    amend_kind = m.group(1).strip() if m else None
    is_amendment = amend_kind in AMENDMENT_PREFIXES
    is_extension = '연장신고서' in nm

    pm = _PERIOD_RE.search(nm)
    period_year = int(pm.group(1)) if pm else None
    period_month = int(pm.group(2)) if pm else None

    if '사업보고서' in nm:
        rt = 'FY'
    elif '반기보고서' in nm:
        rt = 'H1'
    elif '분기보고서' in nm:
        rt = None
        if period_month == 3:
            rt = 'Q1'
        elif period_month == 9:
            rt = 'Q3'
        elif rcept_date is not None:
            # {3,9} 밖(비12월 결산) 또는 파싱 실패 — 접수 구간 fallback
            mo = rcept_date.month
            if 4 <= mo <= 8:
                rt = 'Q1'
            elif mo >= 10 or mo <= 2:
                rt = 'Q3'
    else:
        rt = None
    return DisclosureClass(rt, period_year, period_month, is_amendment, amend_kind, is_extension)


def disclosure_key_year(cls: DisclosureClass, rcept_date) -> Optional[int]:
    """공시 → `disclosures.year` (= financials 의 year = DART bsns_year).

    `[검증된 사실 2026-12-17]` DART bsns_year 는 보고서 기간말 월의 **달력 연도**다 —
    비12월 결산사 표본 6건(FY 2026.03·2025.06·2025.09, H1 2026.03·2025.09·2025.12)에서
    `fnlttSinglAcntAll(bsns_year=Y)` 가 돌려준 rcept_no 의 보고서명 기간 연도가 모두 Y.
    그래서 기간이 파싱되면 period_year 를 그대로 쓴다. 파싱 실패 시에만 종전 역산
    (FY: 1~6월 접수 → 전년, 그 밖: 접수 연도).
    """
    if cls.period_year is not None:
        return cls.period_year
    if rcept_date is None:
        return None
    if cls.report_type == 'FY' and rcept_date.month <= 6:
        return rcept_date.year - 1
    return rcept_date.year


def _years_needing_disclosures(
    collect_targets: list[tuple[int, str]],
    have_types_by_year: dict[int, set[str]],
) -> list[int]:
    """collect_targets 중 DB에 이미 확보된 report_type로 전부 커버되지 않는 연도만 반환.

    VERIFY-INGEST-005 수정의 핵심 판단 로직 — only_reports가 지정돼도 그 연도의
    report_type 공시를 아직 한 번도 못 받았으면 스킵하지 않는다.
    """
    needed_by_year: dict[int, set[str]] = {}
    for yr, rt in collect_targets:
        needed_by_year.setdefault(yr, set()).add(rt)
    return sorted(
        yr for yr, needed in needed_by_year.items()
        if not needed <= have_types_by_year.get(yr, set())
    )


def _upsert_disclosures(cur, ticker: str, items: list[dict]) -> None:
    """공시 목록 → disclosures + disclosure_periods upsert.

    is_amendment 를 **직접 기록**한다 (설계서 v1 §3.1). 종전에는 v8 마이그레이션의 일회성
    UPDATE 로만 채워져 그 뒤 적재분(H1 963/2,043, Q1·Q3 0)이 정정 표시 없이 들어왔다.
    """
    for item in items:
        rcept_no  = (item.get('rcept_no')  or '').strip()
        report_nm = (item.get('report_nm') or '').strip()
        rcept_dt  = (item.get('rcept_dt')  or '').strip()
        bsns_year = item.get('bsns_year')

        try:
            rcept_date = datetime.strptime(rcept_dt, '%Y%m%d').date() if rcept_dt else None
        except ValueError:
            rcept_date = None

        cls = _classify_disclosure(report_nm, rcept_date)
        if not rcept_no or not cls.report_type:
            continue

        # list.json 은 bsns_year 를 주지 않는다. 오면 그것이 1순위.
        year = int(bsns_year) if bsns_year else disclosure_key_year(cls, rcept_date)

        cur.execute(
            """
            INSERT INTO disclosures (rcept_no, ticker, rcept_dt, report_nm, report_type, year, is_amendment)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (rcept_no) DO UPDATE SET
                rcept_dt     = EXCLUDED.rcept_dt,
                report_nm    = EXCLUDED.report_nm,
                report_type  = EXCLUDED.report_type,
                year         = COALESCE(EXCLUDED.year, disclosures.year),
                is_amendment = EXCLUDED.is_amendment
            """,
            (rcept_no, ticker, rcept_date, report_nm, cls.report_type, year, cls.is_amendment),
        )
        cur.execute(
            """
            INSERT INTO disclosure_periods (rcept_no, period_year, period_month, parsed_from)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (rcept_no) DO UPDATE SET
                period_year  = EXCLUDED.period_year,
                period_month = EXCLUDED.period_month,
                parsed_from  = EXCLUDED.parsed_from
            """,
            (rcept_no, cls.period_year, cls.period_month,
             'report_nm' if cls.period_year is not None else 'rcept_dt'),
        )


def _get_valid_collection_targets(ticker: str, conn) -> list[tuple[int, str]]:
    """
    krx_listing_snapshots 기반으로 유효 (year, report_type) 쌍 반환.

    날짜 매핑:
      4월 snapshot → ('FY', snapshot_year - 1)  # 사업보고서
      8월 snapshot → ('H1', snapshot_year)       # 반기보고서

    Q1/Q3는 대응하는 snapshot 월(5월·11월)이 존재하지 않는다
    [검증된 사실 — 2026-07-27 서버 DB 조회: krx_listing_snapshots는 4월·8월만 존재].
    스냅샷 월 기반 생성이 불가능하므로 **상장 구간 ∩ 연도 범위** 방식으로 파생한다:
    해당 연도에 FY 또는 H1 스냅샷이 있으면(=그 사업연도에 상장 상태였음이 확인되면)
    같은 연도의 Q1·Q3도 유효 수집 대상으로 본다. Q1/Q3가 실제로 존재하는지(공시 여부)는
    여기서 판정하지 않는다 — DART가 없으면 get_financial_statement이 빈 응답을 반환할 뿐이다.

    현재 연도(올해) 보정: 사업연도 Y의 FY 스냅샷은 Y+1년 4월에야 찍히므로, 스냅샷만
    쓰면 가장 최근 연도(예: 2026)가 항상 한 해 늦게 listed_years에 들어온다. 그 사이
    2026년 Q1(예: SPEC_13 §7-1 2026-05-20 앵커) 같은 최신 앵커가 데이터 공백이 된다
    [파일럿 확인 2026-07-27: 005930 Q1/Q3가 2016~2025만 채워지고 2026 Q1은 disclosures에
    있는데도 financials가 비어 있었음]. 그래서 스냅샷 존재가 확인된 종목이면(=상장 이력
    자체는 있음) 올해도 항상 후보에 포함한다 — 실제 상폐 등으로 데이터가 없으면
    get_financial_statement이 빈 응답을 반환할 뿐이라 과잉수집 위험은 없다.
    """
    cur = conn.cursor()
    cur.execute(
        "SELECT DISTINCT snapshot_date FROM krx_listing_snapshots WHERE TRIM(ticker) = %s",
        (ticker,),
    )
    rows = cur.fetchall()
    if not rows:
        return []

    fy_h1_targets: set[tuple[int, str]] = set()
    for (d,) in rows:
        if d.month == 4:
            fy_h1_targets.add((d.year - 1, 'FY'))
        elif d.month == 8:
            fy_h1_targets.add((d.year, 'H1'))
        else:
            log.warning(f'{ticker}: 예상치 못한 snapshot_date {d} — FY fallback')
            fy_h1_targets.add((d.year - 1, 'FY'))

    listed_years = {yr for yr, _ in fy_h1_targets}
    listed_years.add(date.today().year)
    targets = set(fy_h1_targets)
    for yr in listed_years:
        targets.add((yr, 'Q1'))
        targets.add((yr, 'Q3'))

    return sorted(targets)


def ingest_company(dart: DartAPI, ticker: str, corp_code: str,
                    start_year: int = 2014,
                    only_reports: tuple[str, ...] = (),
                    year_filter: Optional[int] = None) -> None:
    """단일 회사 재무제표 + 공시 수집.

    only_reports: 비어있으면 DEFAULT_REPORTS(FY+H1), 지정하면 해당 report_type만 수집.
                  Q1/Q3는 _get_valid_collection_targets가 유효 대상으로 잡아도 여기서
                  명시(예: ('Q1','Q3'))해야 실제로 수집된다(DEFAULT_REPORTS 안전장치).
                  H1-only 재수집 시 fs_div를 DB에서 읽어 probe API 콜 절약.
    year_filter:  지정하면 그 사업연도만 수집한다. only_reports 는 report_type 축만
                  좁힐 뿐 연도 축은 열어둔 채라, `--only-reports H1` 만 주면 상장 이후
                  전 연도(2016~2026) H1 을 매번 재수집해 하루 쿼터를 통째로 태운다
                  (2026-08-14 실측: 종목당 ~11 콜). 최신 분기만 따라잡을 때 쓴다.

                  year_filter 가 켜지면 ingest_status_reports 완료 기록을 읽지도 쓰지도
                  않는다 — 그 테이블에는 연도 차원이 없어서, 한 연도만 받고 'H1 완료'로
                  적으면 이후 다른 연도 H1 수집이 통째로 스킵된다.
    """
    end_year = date.today().year

    with db_conn() as conn:
        cur = conn.cursor()

        # KRX 스냅샷 기반 유효 (year, report_type) 결정
        valid_targets = _get_valid_collection_targets(ticker, conn)
        if not valid_targets:
            log.warning(f'{ticker}: krx_listing_snapshots 미등장 — 건너뜀')
            cur.execute(
                """
                INSERT INTO ingest_status (ticker, status, last_attempt, error_msg)
                VALUES (%s, 'skipped', now(), 'KRX 스냅샷 미등장')
                ON CONFLICT (ticker) DO UPDATE SET
                    status       = 'skipped',
                    last_attempt = now(),
                    error_msg    = 'KRX 스냅샷 미등장'
                """,
                (ticker,),
            )
            return

        # only_reports 필터 적용 — 비어있으면 DEFAULT_REPORTS(FY+H1)로 제한.
        # valid_targets에는 Q1/Q3가 포함되지만 명시 요청 없이는 수집하지 않는다.
        active_report_types = only_reports if only_reports else DEFAULT_REPORTS
        collect_targets = [(yr, rt) for yr, rt in valid_targets if rt in active_report_types]
        if year_filter is not None:
            collect_targets = [(yr, rt) for yr, rt in collect_targets if yr == year_filter]

        if not collect_targets:
            return

        # only_reports 모드는 skip_if_done을 쓰지 않는다(ingest_all 참조 — ticker 단위
        # ingest_status가 FY+H1 최초 수집 시점에 이미 'done'이라 그걸 기준으로 스킵하면
        # only_reports 요청 자체가 전부 걸러진다). 그 대신 ingest_status_reports(migration v9,
        # report_type 단위)로 완료 여부를 직접 판단한다.
        # financials 테이블 내용으로 "대상이 다 있는지" 추론하는 방식은 쓰지 않는다 — 오래된
        # 연도(DART에 원래 데이터 없음)·아직 마감 안 된 최신 분기 때문에 그 방식은 영원히
        # "미완료"로 잡혀 매번 처음부터 재수집하게 된다(2026-07-27 파일럿에서 확인).
        if only_reports and year_filter is None:
            cur.execute(
                "SELECT report_type FROM ingest_status_reports WHERE ticker=%s AND report_type = ANY(%s)",
                (ticker, list(only_reports)),
            )
            done_types = {row[0] for row in cur.fetchall()}
            if set(only_reports) <= done_types:
                log.info(f'{ticker}: only_reports={only_reports} 전부 이전에 완료됨 — 건너뜀')
                return

        # FY 미포함 모드(H1-only, Q1/Q3-only 등): fs_div 결정이 기존 FY 데이터에 의존하므로
        # FY 없는 종목은 건너뜀 (status 유지 → 전체 재수집 대상으로 남김)
        if only_reports and 'FY' not in only_reports:
            cur.execute(
                "SELECT 1 FROM financials WHERE ticker=%s AND report_type='FY' LIMIT 1",
                (ticker,),
            )
            if not cur.fetchone():
                log.info(f'{ticker}: only_reports={only_reports} — FY 데이터 없음, 건너뜀 (전체 재수집 필요)')
                return

        # 공시 목록 수집.
        # 전체 수집(only_reports 없음)은 기존과 동일하게 매번 재수집 — 정정공시 갱신 포착 목적.
        # only_reports 모드는 예전엔 무조건 스킵했는데(API 콜 절약), 그러면 한 번도
        # disclosures를 수집한 적 없는 report_type(예: Q1/Q3 최초 도입)에서 공시일이 영영
        # 저장 안 돼 fallback_used=TRUE가 대량 발생한다 — H1 52% 누락 사태의 재현
        # (VERIFY-INGEST-005). 이미 확보한 연도만 정확히 걸러내 그 위험만 없앤다.
        if only_reports:
            target_years = sorted({yr for yr, _ in collect_targets})
            have_types_by_year: dict[int, set[str]] = {}
            for year in target_years:
                cur.execute(
                    "SELECT DISTINCT report_type FROM disclosures WHERE ticker=%s AND year=%s",
                    (ticker, year),
                )
                have_types_by_year[year] = {row[0] for row in cur.fetchall()}
            years_to_fetch = _years_needing_disclosures(collect_targets, have_types_by_year)
        else:
            years_to_fetch = sorted({yr for yr, _ in collect_targets})

        for year in years_to_fetch:
            disclosures = dart.get_disclosures(corp_code, year)
            _upsert_disclosures(cur, ticker, disclosures)
            time.sleep(0.05)

        # fs_div 결정
        # only_reports 지정 시: DB 기존 FY 데이터에서 읽어 probe 콜 절약
        # 전체 수집 시: DART probe
        fs_div = None
        if only_reports:
            cur.execute(
                "SELECT DISTINCT fs_div FROM financials WHERE ticker=%s AND report_type='FY' LIMIT 1",
                (ticker,),
            )
            row = cur.fetchone()
            if row:
                fs_div = row[0]

        if not fs_div:
            max_fy_year = max((yr for yr, rt in valid_targets if rt == 'FY'), default=None)
            probe_years = [max_fy_year, max_fy_year - 1] if max_fy_year else [end_year, end_year - 1]
            fs_div = 'OFS'
            for check_year in probe_years:
                probe = dart.get_financial_statement(corp_code, check_year, REPRT_CODE['FY'], 'CFS')
                if probe:
                    fs_div = 'CFS'
                    break
                time.sleep(0.1)

        log.info(f'{ticker} fs_div={fs_div}')

        # 재무제표 수집 (KRX 유효 쌍 중 collect_targets만)
        total = 0
        for year, report_type in collect_targets:
            reprt_code = REPRT_CODE[report_type]
            items = dart.get_financial_statement(corp_code, year, reprt_code, fs_div)
            used_div = fs_div

            # 연결↔별도 폴백. fs_div 는 종목당 한 번(최근 FY 기준)만 정하는데, 자회사를
            # 정리한 회사는 그 시점부터 연결을 못 내고 별도만 낸다. 반대 방향도 있다 —
            # 최근이 연결이면 초기의 별도 시기가 통째로 날아간다.
            # 폴백이 없으면 DART 에 멀쩡히 있는 재무제표를 `0개 계정 저장` 으로 조용히
            # 버린다. 에러가 아니라 로그만 남아 여태 안 보였다.
            #   2026-08-16 실측: 45개사(수집대상의 1.8%), 누락 342구간(회사당 평균 7.6).
            #   001750 은 24구간 중 23개가 비어 있었다.
            # 소비 쪽은 원래 혼재를 전제하고 CFS 우선 규칙을 갖고 있다 —
            #   data_access.load_pit_series_ttm(ROW_NUMBER ... CFS THEN 1)
            #   dq_gate._load_accounts(CORR-GATE-001, ORDER BY OFS 먼저→CFS 덮어쓰기)
            # 즉 이 폴백은 설계를 어기는 게 아니라 어긋나 있던 수집을 설계에 맞춘다.
            if not items:
                alt_div = 'OFS' if fs_div == 'CFS' else 'CFS'
                items = dart.get_financial_statement(corp_code, year, reprt_code, alt_div)
                if items:
                    used_div = alt_div
                    log.info(f'{ticker} {year} {report_type}: '
                             f'{fs_div} 없음 → {alt_div} 로 수집 ({len(items)}행)')
                time.sleep(0.1)

            if items:
                n = _upsert_financials(
                    cur, ticker, corp_code, year, report_type, used_div, items
                )
                total += n
                _deduplicate_equity_variants(cur, ticker, year, report_type, used_div)
                try:
                    _check_bs_integrity(cur, ticker, year, report_type, used_div)
                    _check_frmtrm_consistency(cur, ticker, year, report_type, used_div)
                except Exception as e:
                    log.warning(f'{ticker} {year} {report_type} 검증 오류(무시): {e}')
            time.sleep(0.1)

        # ingest_status 갱신
        cur.execute(
            """
            INSERT INTO ingest_status (ticker, status, last_attempt, call_count)
            VALUES (%s, 'done', now(), 1)
            ON CONFLICT (ticker) DO UPDATE SET
                status       = 'done',
                last_attempt = now(),
                call_count   = ingest_status.call_count + 1,
                error_msg    = NULL
            """,
            (ticker,),
        )

        # only_reports 모드는 report_type 단위 완료도 기록 (다일 분산 실행 재개용, migration v9).
        # collect_targets에 실제로 등장한 report_type만 완료 처리 — only_reports에 있어도
        # 이 종목에 해당 report_type의 유효 대상 자체가 없었으면 완료로 잘못 기록하지 않는다.
        if only_reports and year_filter is None:
            attempted_types = sorted({rt for _, rt in collect_targets})
            cur.executemany(
                """
                INSERT INTO ingest_status_reports (ticker, report_type, status, last_attempt)
                VALUES (%s, %s, 'done', now())
                ON CONFLICT (ticker, report_type) DO UPDATE SET
                    status       = 'done',
                    last_attempt = now()
                """,
                [(ticker, rt) for rt in attempted_types],
            )

        log.info(f'{ticker} 완료: {total}개 계정 저장 ({len(collect_targets)}쌍 대상)')


def _mark_error(ticker: str, msg: str) -> None:
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO ingest_status (ticker, status, last_attempt, error_msg)
            VALUES (%s, 'error', now(), %s)
            ON CONFLICT (ticker) DO UPDATE SET
                status       = 'error',
                last_attempt = now(),
                error_msg    = EXCLUDED.error_msg
            """,
            (ticker, msg[:500]),
        )



def ingest_all(skip_if_done: bool = False, max_tickers: int = 0,
               only_reports: tuple[str, ...] = (),
               shard_index: int = 0, shard_total: int = 1,
               year_filter: Optional[int] = None) -> None:
    """stocks 테이블 전종목 DART 수집 (14일+ 분산 실행).

    max_tickers > 0 이면 해당 수만큼만 처리하고 중단 (파일럿/일별 분산용).
    only_reports: 비어있으면 DEFAULT_REPORTS(FY+H1), ('H1',) 이면 H1만 재수집 (FY 보존),
                  ('Q1','Q3') 이면 분기만 명시 수집 (Q-A1, SPEC_13 §5-7).
    shard_total > 1: 종목 목록을 shard_total개로 나눠 shard_index번째 몫만 처리.
                     서로 다른 DART_API_KEY로 동시 실행해 쿼터를 병렬 소모할 때 사용
                     (겹치는 종목이 없어야 쿼터 낭비가 없다).
    """
    dart = DartAPI()

    with db_conn() as conn:
        cur = conn.cursor()
        # corp_code 없는 종목은 매핑 먼저
        cur.execute("SELECT 1 FROM stocks WHERE corp_code IS NULL LIMIT 1")
        if cur.fetchone():
            log.info('법인코드 미매핑 종목 발견 — 매핑 실행')
            init_corp_codes(dart)

        # 수집 대상 조회
        # only_reports 지정 시: skip_if_done 무시하고 FY 있는 전종목 대상
        if only_reports:
            cur.execute("""
                SELECT DISTINCT s.ticker, s.corp_code
                FROM stocks s
                WHERE s.is_excluded = FALSE AND s.corp_code IS NOT NULL
                ORDER BY s.ticker
            """)
        elif skip_if_done:
            cur.execute("""
                SELECT s.ticker, s.corp_code
                FROM stocks s
                LEFT JOIN ingest_status i ON i.ticker = s.ticker
                WHERE s.is_excluded = FALSE
                  AND s.corp_code IS NOT NULL
                  AND (i.status IS NULL OR i.status NOT IN ('done', 'skipped'))
                ORDER BY s.ticker
            """)
        else:
            cur.execute("""
                SELECT ticker, corp_code FROM stocks
                WHERE is_excluded = FALSE AND corp_code IS NOT NULL
                ORDER BY ticker
            """)
        targets = cur.fetchall()

    if shard_total > 1:
        targets = targets[shard_index::shard_total]
    if max_tickers > 0:
        targets = targets[:max_tickers]
    total = len(targets)
    log.info(f'DART 수집 대상: {total}개 종목 (only_reports={only_reports or "전체"}, '
             f'year={year_filter or "전체"}, shard={shard_index}/{shard_total})')
    for i, (ticker, corp_code) in enumerate(targets, 1):
        try:
            ingest_company(dart, ticker, corp_code, only_reports=only_reports,
                           year_filter=year_filter)
        except QuotaExceededError as e:
            log.error(f'[{i}/{total}] {ticker} 쿼터 초과 — 배치 중단')
            _mark_error(ticker, str(e))
            break
        except Exception as e:
            log.error(f'[{i}/{total}] {ticker} 수집 실패: {e}')
            _mark_error(ticker, str(e))
        else:
            if i % 100 == 0:
                log.info(f'진행: {i}/{total} ({i/total:.1%}) 완료')


# ── CLI ────────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--skip-if-done', action='store_true')
    parser.add_argument('--max-tickers', type=int, default=0,
                        help='처리 종목 수 제한 (0=무제한). 파일럿/일별 분산용')
    parser.add_argument('--ticker', help='단일 종목 테스트')
    parser.add_argument('--h1-only', action='store_true',
                        help='H1(반기) 데이터만 재수집. FY 보존, fs_div는 DB에서 읽음')
    parser.add_argument('--only-reports', nargs='+', choices=['FY', 'H1', 'Q1', 'Q3'],
                        help='명시한 report_type만 수집 (예: --only-reports Q1 Q3). '
                             'DEFAULT_REPORTS(FY+H1) 안전장치를 우회하는 유일한 경로 — '
                             'Q1/Q3 실제 수집(쿼터 소모)은 반드시 이 플래그로 명시한다.')
    parser.add_argument('--year', type=int, default=None,
                        help='이 사업연도만 수집 (예: --year 2026). 지정하지 않으면 상장 이후 '
                             '전 연도를 재수집해 쿼터를 대량 소모한다 — 최신 분기 따라잡기엔 필수.')
    parser.add_argument('--shard-index', type=int, default=0,
                        help='병렬 실행 시 이 프로세스가 맡을 몫의 인덱스 (0-base)')
    parser.add_argument('--shard-total', type=int, default=1,
                        help='병렬 실행 총 개수. 서로 다른 DART_API_KEY로 동시 실행할 때 '
                             '종목을 겹치지 않게 나눠 쿼터를 병렬 소모')
    args = parser.parse_args()
    if args.skip_if_done:
        configure_logging('dart_retry.log')

    if args.only_reports:
        only_reports: tuple[str, ...] = tuple(args.only_reports)
    elif args.h1_only:
        only_reports = ('H1',)
    else:
        only_reports = ()

    dart = DartAPI()

    if args.ticker:
        with db_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT corp_code FROM stocks WHERE ticker = %s", (args.ticker,))
            row = cur.fetchone()
        if not row or not row[0]:
            log.error(f'{args.ticker} corp_code 없음 — universe_loader --init 먼저 실행')
            return
        ingest_company(dart, args.ticker, row[0], only_reports=only_reports,
                       year_filter=args.year)
    else:
        ingest_all(skip_if_done=args.skip_if_done, max_tickers=args.max_tickers,
                   only_reports=only_reports,
                   shard_index=args.shard_index, shard_total=args.shard_total,
                   year_filter=args.year)


if __name__ == '__main__':
    main()
