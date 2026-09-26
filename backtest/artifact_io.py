"""산출물 JSON 을 **압축 여부와 무관하게** 읽고 쓴다.

## 왜 있는가

`[검증된 사실]` 이 저장소의 git 추적분 5.2MB 중 1.9MB 가 기계 생성 `.json`/`.csv` 다.
구조가 반복적이라 gzip 이 **2~4% 로 줄인다** (140KB 짜리 selection tape 가 6KB).
지식베이스 인덱싱 한도가 그 원문을 통째로 먹고 있었다 — `experiments/` 의 6개 파일군을
이미 같은 이유로 미추적 전환했던 것과 같은 문제다 (CLAUDE.md 「실험 산출물 취급」).

미추적 대신 **압축**을 고른 이유: 미추적은 파일이 git 밖으로 나가 새 클론에서 사라지고
버전 관리도 끊긴다. 압축은 아무것도 잃지 않는다 — 바이트만 줄고 이력은 그대로다.

## 계약

- `read_json(path)` — `path` 가 없으면 `path + '.gz'` 를 읽는다. 둘 다 없으면 `None`.
  **소비처는 어느 쪽이 디스크에 있는지 몰라도 된다.**
- `write_json(path, obj, compress=…)` — 압축해 쓰면 비압축본을 지운다(그 반대도).
  두 세대가 같은 이름으로 공존하면 어느 쪽을 읽었는지 말할 수 없게 된다.
- `stems(dir, '.json')` — 압축·비압축을 **한 집합**으로 훑는다. glob 을 직접 쓰면
  압축본이 조용히 목록에서 빠져 시험이 0건을 돌고도 통과한다.

`.gz` 규약은 등록부와 같다 — `baseline_registry.file_digest` 가 `.gz` 를 raw 로 해시한다.
"""
from __future__ import annotations

import gzip
import json
from pathlib import Path

#: 압축본 접미사. 한 곳에만 둔다 — 문자열을 여기저기 적으면 갈라진다.
GZ = '.gz'


def resolve(path: str | Path) -> Path | None:
    """실제로 디스크에 있는 쪽. 비압축본을 먼저 본다. 둘 다 없으면 `None`."""
    p = Path(path)
    if p.exists():
        return p
    gz = p.with_name(p.name + GZ)
    return gz if gz.exists() else None


def exists(path: str | Path) -> bool:
    return resolve(path) is not None


def read_bytes(path: str | Path) -> bytes | None:
    """압축 여부와 무관한 원문 바이트. 없으면 `None`."""
    p = resolve(path)
    if p is None:
        return None
    if p.name.endswith(GZ):
        with gzip.open(p, 'rb') as f:
            return f.read()
    return p.read_bytes()


def read_json(path: str | Path):
    """`path` 또는 `path.gz` 의 JSON. 없으면 `None`.

    **없는 것과 비어 있는 것을 구분한다** — 호출자가 `None` 을 보고 판단하게 한다.
    조용히 `{}` 나 `[]` 로 메우지 않는다.
    """
    raw = read_bytes(path)
    return None if raw is None else json.loads(raw.decode('utf-8'))


def write_json(path: str | Path, obj, *, compress: bool = False, indent: int = 2) -> Path:
    """JSON 을 쓴다. **반대 세대는 지운다.**

    같은 이름의 압축본과 비압축본이 함께 있으면 `resolve()` 가 비압축본을 고르고,
    압축본은 조용히 낡는다. 그런 상태를 애초에 만들지 않는다.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(obj, ensure_ascii=False, indent=indent).encode('utf-8')
    gz = p.with_name(p.name + GZ)
    if compress:
        with gzip.open(gz, 'wb') as f:
            f.write(data)
        p.unlink(missing_ok=True)
        return gz
    p.write_bytes(data)
    gz.unlink(missing_ok=True)
    return p


def stems(directory: str | Path, suffix: str = '.json') -> list[str]:
    """디렉토리 안 `*{suffix}` 와 `*{suffix}.gz` 의 **stem 합집합**, 정렬.

    압축본을 빠뜨리면 파라미터라이즈된 시험이 0건을 돌고도 통과한다 — 아무것도
    검사하지 않았는데 초록불이 되는, 이 저장소가 반복해 잡은 유형이다.
    """
    d = Path(directory)
    if not d.is_dir():
        return []
    out = set()
    for p in d.iterdir():
        n = p.name
        if n.endswith(suffix + GZ):
            out.add(n[:-len(suffix + GZ)])
        elif n.endswith(suffix):
            out.add(n[:-len(suffix)])
    return sorted(out)
