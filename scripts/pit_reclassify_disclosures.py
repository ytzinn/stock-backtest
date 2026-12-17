"""
기존 공시 행 재분류 — disclosures.year·is_amendment 를 report_nm 에서 다시 산출 (DART 호출 0).

설계서 `docs/설계/DESIGN_PIT_AB_fix_v1.md` §3.2 (2026-12-17 사용자 승인). 재작성 경로
`pit_reclassify` (ingest.fin_rewrite). 신규 적재와 **같은 함수**로 분류한다
(dart_ingest._classify_disclosure · disclosure_key_year) — 두 규칙이 갈라지지 않게.

기본은 --dry-run (변경 전후 표만 출력). 쓰기는 --apply + --confirm-db DBNAME:PORT 가
실제 접속 대상과 같을 때만 (5433 운영에 실수로 붙지 않게).

    python -m scripts.pit_reclassify_disclosures                       # dry-run
    python -m scripts.pit_reclassify_disclosures --json out.json       # 변경 목록 저장
    python -m scripts.pit_reclassify_disclosures --apply --confirm-db pitfix_scratch:5438

disclosure_periods (v14) 가 없으면 실패한다 — 마이그레이션 먼저.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter

from psycopg2.extras import execute_values

from ingest.connection import get_connection
from ingest.dart_ingest import _classify_disclosure, disclosure_key_year
from ingest.fin_rewrite import REWRITE_REASONS, check_rewrite


def plan(rows):
    """rows: (rcept_no, ticker, rcept_dt, report_nm, report_type, year, is_amendment).

    반환: (changes, periods). changes = 바뀌는 행의 dict 목록, periods = disclosure_periods 행.
    """
    changes, periods = [], []
    for rcept_no, ticker, rcept_dt, report_nm, rt, year, is_am in rows:
        cls = _classify_disclosure(report_nm or '', rcept_dt)
        periods.append((rcept_no, cls.period_year, cls.period_month,
                        'report_nm' if cls.period_year is not None else 'rcept_dt'))
        new_rt = cls.report_type or rt          # 분류 불가면 기존 유지 (행을 지우지 않는다)
        new_year = disclosure_key_year(cls, rcept_dt) if cls.report_type else year
        if new_year is None:
            new_year = year
        new_am = bool(cls.is_amendment)
        old_am = bool(is_am)
        if (new_rt, new_year, new_am) != (rt, year, old_am):
            changes.append(dict(rcept_no=rcept_no, ticker=ticker, report_nm=report_nm,
                                rcept_dt=str(rcept_dt), old_type=rt, new_type=new_rt,
                                old_year=year, new_year=new_year,
                                old_am=old_am, new_am=new_am, amend_kind=cls.amend_kind,
                                is_extension=cls.is_extension))
    return changes, periods


def apply_changes(cur, changes, periods, *, rewrite_reason: str) -> None:
    """plan() 결과를 쓴다. disclosures 는 바뀌는 행만, disclosure_periods 는 전체 upsert."""
    check_rewrite('apply_changes', rewrite_reason)
    if changes:
        execute_values(cur, """
            UPDATE disclosures d SET report_type = v.rt, year = v.yr, is_amendment = v.am
            FROM (VALUES %s) AS v(rcept_no, rt, yr, am)
            WHERE d.rcept_no = v.rcept_no
        """, [(c['rcept_no'], c['new_type'], c['new_year'], c['new_am']) for c in changes],
            template='(%s, %s, %s::int, %s::boolean)', page_size=2000)
    if periods:
        execute_values(cur, """
            INSERT INTO disclosure_periods (rcept_no, period_year, period_month, parsed_from)
            VALUES %s
            ON CONFLICT (rcept_no) DO UPDATE SET
                period_year = EXCLUDED.period_year, period_month = EXCLUDED.period_month,
                parsed_from = EXCLUDED.parsed_from
        """, periods, page_size=5000)


def summarize(rows, changes) -> list[tuple]:
    """보고서별 표: 행 수, 연도 이동, 정정 F→T, T→F, 보고서 종류 변경, 영향 키(이동 전·후 합집합)."""
    total = Counter(r[4] for r in rows)
    out = []
    for rt in ('FY', 'H1', 'Q1', 'Q3'):
        ch = [c for c in changes if c['old_type'] == rt]
        moved = sum(c['old_year'] != c['new_year'] for c in ch)
        f2t = sum((not c['old_am']) and c['new_am'] for c in ch)
        t2f = sum(c['old_am'] and (not c['new_am']) for c in ch)
        tchg = sum(c['old_type'] != c['new_type'] for c in ch)
        keys = {(c['ticker'], c['old_year'], c['old_type']) for c in ch} | \
               {(c['ticker'], c['new_year'], c['new_type']) for c in ch}
        out.append((rt, total.get(rt, 0), moved, f2t, t2f, tchg, len(keys)))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[1])
    ap.add_argument('--apply', action='store_true', help='실제로 쓴다 (기본 dry-run)')
    ap.add_argument('--confirm-db', help='DBNAME:PORT — --apply 시 실제 접속 대상과 같아야 한다')
    ap.add_argument('--rewrite-reason', default=None, choices=sorted(REWRITE_REASONS),
                    help='--apply 시 필수 (ingest.fin_rewrite)')
    ap.add_argument('--json', help='변경 목록을 이 파일에 저장')
    args = ap.parse_args()

    if args.apply:
        check_rewrite('pit_reclassify_disclosures', args.rewrite_reason or '')
    conn = get_connection()
    target = f'{conn.info.dbname}:{conn.info.port}'
    print(f'접속 대상: {target}')
    if args.apply and args.confirm_db != target:
        print(f'중단: --confirm-db {args.confirm_db!r} ≠ 실제 {target!r}', file=sys.stderr)
        sys.exit(2)

    with conn:
        cur = conn.cursor()
        cur.execute("SELECT to_regclass('disclosure_periods') IS NOT NULL")
        if not cur.fetchone()[0]:
            print('중단: disclosure_periods 없음 — ingest/migrations/v14_disclosure_periods.sql 먼저',
                  file=sys.stderr)
            sys.exit(2)
        cur.execute("""
            SELECT rcept_no, ticker, rcept_dt, report_nm, report_type, year, is_amendment
            FROM disclosures ORDER BY rcept_no
        """)
        rows = cur.fetchall()
        changes, periods = plan(rows)

        print('\n| 보고서 | 공시 행 | 연도 이동 | 정정 F→T | 정정 T→F | 종류 변경 | 영향 키 |')
        print('|---|---:|---:|---:|---:|---:|---:|')
        for r in summarize(rows, changes):
            print('| ' + ' | '.join(str(x) for x in r) + ' |')
        kinds = Counter((c['amend_kind'], c['old_am'], c['new_am']) for c in changes
                        if c['old_am'] != c['new_am'])
        print('\n정정 표시 변경 (접두, 전, 후): ' +
              ', '.join(f'{k}={v}' for k, v in sorted(kinds.items(), key=str)))
        print(f'변경 행 합계 {len(changes)} / {len(rows)}')

        if args.json:
            with open(args.json, 'w', encoding='utf-8') as f:
                json.dump(changes, f, ensure_ascii=False)
            print(f'변경 목록 → {args.json}')

        if not args.apply:
            print('\n[dry-run] 쓰지 않았다. --apply --confirm-db DBNAME:PORT --rewrite-reason pit_reclassify')
            conn.rollback()
            return

        apply_changes(cur, changes, periods, rewrite_reason=args.rewrite_reason)
        print(f'\n적용: disclosures {len(changes)}행 갱신, disclosure_periods {len(periods)}행')


if __name__ == '__main__':
    main()
