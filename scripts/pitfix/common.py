"""PIT-A/B 적용 스크립트 공용 — 접속 대상 강제 + DART 호출 장부.

**ingest 모듈보다 먼저 import 한다** (환경변수를 선점해 ingest.connection 의 load_dotenv 가
DB_* 를 덮어쓰지 못하게). 실행은 저장소 루트에서 `python -I -m scripts.pitfix.<모듈>`.

대상 (환경변수 PITFIX_TARGET):
  scratch (기본) — 임시 인스턴스 pitfix_scratch (127.0.0.1:5438, _scratch_marker 필수)
  prod           — 운영 backtest:5433. PITFIX_CONFIRM='backtest:5433' 이 있어야 하고,
                   쓰기 전 guard() 가 /tmp/backtest_ingest.lock 이 배타 잠금(flock -x)으로
                   잡혀 있는지 확인한다 (공유 잠금 시도가 실패해야 통과). 운영 DB 접속 정보는
                   운영 .env 를 로드만 한다(열람·출력 안 함).
작업 파일(상태·장부·캐시)은 ~/.ingest_work/pitfix (PITFIX_WORK 로 변경 가능).
"""
import fcntl, json, os, sys, time
from pathlib import Path

WORK = Path(os.environ.get('PITFIX_WORK', str(Path.home() / '.ingest_work' / 'pitfix')))
WORK.mkdir(parents=True, exist_ok=True)
LEDGER = WORK / 'dart_calls.jsonl'
TARGET = os.environ.get('PITFIX_TARGET', 'scratch')
LOCK = '/tmp/backtest_ingest.lock'

if TARGET == 'scratch':
    PORT, DB = 5438, 'pitfix_scratch'
    os.environ['DB_HOST'] = '127.0.0.1'
    os.environ['DB_PORT'] = str(PORT)
    os.environ['DB_NAME'] = DB
    os.environ['DB_USER'] = 'postgres'
    os.environ['DB_PASSWORD'] = (WORK / 'scratch_pw').read_text().strip()
elif TARGET == 'prod':
    PORT, DB = 5433, 'backtest'
    if os.environ.get('PITFIX_CONFIRM') != f'{DB}:{PORT}':
        raise SystemExit("prod: PITFIX_CONFIRM='backtest:5433' 필요")
    for k in ('DB_HOST', 'DB_PORT', 'DB_NAME', 'DB_USER', 'DB_PASSWORD'):
        os.environ.pop(k, None)
else:
    raise SystemExit(f'PITFIX_TARGET={TARGET!r} — scratch|prod')
os.environ.setdefault('BACKTEST_LOG_DIR', str(WORK / 'logs'))
(WORK / 'logs').mkdir(exist_ok=True)
from dotenv import load_dotenv
load_dotenv('/opt/stock-backtest/.env', override=False)   # DART 키 (prod 는 DB 접속 정보도)


def _exclusive_lock_held() -> bool:
    with open(LOCK, 'a') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
        return False


def guard(conn):
    """쓰기 전에 반드시 호출. 대상이 아니면 즉시 종료."""
    port, db = int(conn.info.port), conn.info.dbname
    if port != PORT or db != DB:
        raise SystemExit(f'GUARD: 접속 {db}:{port} ≠ 기대 {DB}:{PORT}')
    if TARGET == 'scratch':
        with conn.cursor() as cur:
            cur.execute("SELECT name FROM _scratch_marker")
            if cur.fetchone()[0] != 'pitfix_scratch':
                raise SystemExit('GUARD: _scratch_marker 불일치')
    elif not _exclusive_lock_held():
        raise SystemExit(f'GUARD: {LOCK} 배타 잠금 없음 — flock -x 아래에서만 운영에 쓴다')
    return f'{db}:{port}'


class Ledger:
    """requests.Session.get 을 감싸 DART 호출을 단계별로 센다 (장부 = WORK/dart_calls.jsonl)."""
    def __init__(self, stage):
        self.stage = f'{TARGET}:{stage}' if TARGET != 'scratch' else stage
        self.n = 0

    def wrap(self, session):
        orig = session.get
        led = self

        def get(url, *a, **kw):
            led.n += 1
            r = orig(url, *a, **kw)
            st = None
            if 'json' in r.headers.get('Content-Type', ''):
                try:
                    st = r.json().get('status')
                except Exception:
                    pass
            with open(LEDGER, 'a') as f:
                f.write(json.dumps({'t': time.strftime('%Y-%m-%dT%H:%M:%S'), 'stage': led.stage,
                                    'ep': url.rsplit('/', 1)[-1], 'status': st}) + '\n')
            return r
        session.get = get
        return session
