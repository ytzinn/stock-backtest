"""python -I 실행용 런처 — -I 는 현재 폴더를 sys.path 에서 빼므로 저장소 루트를 명시해 넣는다 (CLAUDE.md).

    /opt/stock-backtest/venv/bin/python -I scripts/pitfix/run.py MODULE [args...]
    예) PITFIX_TARGET=scratch python -I scripts/pitfix/run.py measure_exposure
"""
import os, runpy, sys
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT); os.chdir(ROOT)
import scripts.pitfix.common  # noqa: E402,F401 — 대상 DB 환경변수·.env 를 어떤 ingest 모듈보다 먼저
mod = sys.argv[1]
mod = mod if '.' in mod else f'scripts.pitfix.{mod}'
sys.argv = [mod] + sys.argv[2:]
runpy.run_module(mod, run_name='__main__', alter_sys=True)
