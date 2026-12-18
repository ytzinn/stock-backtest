"""§3.5 PIT 재빌드 + 게이트 재평가 (임시 DB 전용, pit_reclassify)."""
import sys, time
from pathlib import Path
from scripts.pitfix import common as P
from ingest.connection import get_connection
c = get_connection(); print('GUARD', P.guard(c), flush=True); c.close()
from ingest import pit_loader, dq_gate
t0 = time.time()
if '--skip-pit' not in sys.argv:
    pit_loader.build_financials_pit(rewrite_reason='pit_reclassify'); print('pit done', round(time.time()-t0), flush=True)
dq_gate.evaluate_all(rewrite_reason='pit_reclassify'); print('gate done', round(time.time()-t0), flush=True)
