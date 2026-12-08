"""File-based session storage. Swap for PostgreSQL + S3/R2 later."""
import json
import os
import re
from pathlib import Path

DATA_DIR = Path(os.getenv("DATA_DIR", "data")).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)

# New sessions are "recording-1", "recording-2", ...; old UUID folders still work.
_ID_RE = re.compile(r"^(recording-\d+|[0-9a-f-]{36})$")


def session_dir(session_id: str) -> Path:
    return DATA_DIR / session_id

def new_session() -> str:
    """Creates the next folder: recording-1, recording-2, ... and returns its id."""
    nums = [int(m.group(1)) for d in DATA_DIR.iterdir() if (m := re.fullmatch(r"recording-(\d+)", d.name))]
    n = max(nums, default=0) + 1
    while True:
        sid = f"recording-{n}"
        try:
            session_dir(sid).mkdir()
            return sid
        except FileExistsError:
            n += 1


def exists(session_id: str | None) -> bool:
    return bool(session_id and _ID_RE.match(session_id) and (session_dir(session_id) / "session.json").exists())


def read_meta(session_id: str) -> dict:
    return json.loads((session_dir(session_id) / "session.json").read_text(encoding="utf-8"))
def write_meta(session_id: str, meta: dict) -> None:
   (session_dir(session_id) / "session.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

def update_meta(session_id: str, **changes) -> dict:
    meta = read_meta(session_id)
    meta.update(changes)
    write_meta(session_id, meta)
    return meta
