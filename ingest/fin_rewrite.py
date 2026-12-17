"""
재무 테이블 과거 행 재작성 허용 경로 (DRIFT-INGEST-001 의 재무 쪽).

`[2026-12-17 사용자 승인]` 설계서 `docs/설계/DESIGN_PIT_AB_fix_v1.md` §4 (가):
재무 쪽 `REWRITE_REASONS = {'pit_reclassify'}` 신설 + **실행 시점 검사**
(price_ingest·market_cap_ingest 와 같은 방식 — 주석이 아니라 코드가 강제한다).

이 사유가 여는 기존 행 재작성 (그 밖은 없다):
  - disclosures.year·is_amendment 재분류        (scripts/pit_reclassify_disclosures.py)
  - financials.original_amount 채움(NULL 칸) · 해석 오류로 판정된 칸 재추출
                                                 (ingest/xbrl_historical_ingest.py, 부록 B.3-4)
  - financials_pit 재빌드                        (ingest/pit_loader.build_financials_pit)
  - universe_gate_pit 재평가                     (ingest/dq_gate.evaluate_all / evaluate_ticker)

**새 사유 추가는 사용자 승인 필요.** 일상 증분(크론 재개 후 신규 공시 반영)용 사유는
아직 없다 — 크론 재개(설계서 §6 7단계) 전에 결정할 항목이다.
"""
from __future__ import annotations

REWRITE_REASONS = frozenset({'pit_reclassify'})


def check_rewrite(who: str, reason: str) -> None:
    """허용 목록 밖이면 ValueError. DB·네트워크에 닿기 **전에** 호출한다."""
    if reason not in REWRITE_REASONS:
        raise ValueError(
            f'{who}: 재무 과거 행 재작성은 {sorted(REWRITE_REASONS)} 경로에서만 허용된다 '
            f'(받은 값: {reason!r}) — DRIFT-INGEST-001'
        )
