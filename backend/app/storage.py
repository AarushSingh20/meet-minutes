"""Where a recording's data lives.

Database (Postgres on Supabase, or local SQLite):
  sessions      one row per recording: its settings and status ("meta")
  session_docs  the transcript, the minutes and the Meet speaker timeline of each recording
Local disk (DATA_DIR/<session id>/): ONLY the temporary audio, which is deleted after the transcript
is made. Nothing else is kept on the server's disk, so the server can be replaced at any time.
"""
import json
import os
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .db import PG, BIGINT, PK, db

DATA_DIR = Path(os.getenv("DATA_DIR", "data")).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)

# New sessions are "recording-1", "recording-2", ...; old UUID ids are still accepted.
_ID_RE = re.compile(r"^(recording-\d+|[0-9a-f-]{36})$")


def _init() -> None:
    with db() as c:
        c.execute(f"""CREATE TABLE IF NOT EXISTS sessions (
                id {PK},
                session_id TEXT UNIQUE NOT NULL,
                meta TEXT NOT NULL,
                created_at TEXT NOT NULL
            )""")
        c.execute("""CREATE TABLE IF NOT EXISTS session_docs (
                session_id TEXT NOT NULL,
                name TEXT NOT NULL,
                data TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (session_id, name)
            )""")


_init()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------- temporary audio on disk ----------

def session_dir(session_id: str, create: bool = False) -> Path:
    d = DATA_DIR / session_id
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


# ---------- sessions ----------

def new_session() -> str:
    """Creates the next recording id (recording-1, recording-2, ...) and returns it."""
    with db() as c:
        row = c.execute(
            "INSERT INTO sessions (session_id, meta, created_at) VALUES (?, ?, ?) RETURNING id",
            ("pending-" + uuid.uuid4().hex, "{}", _now()),
        ).fetchone()
        n = row["id"]
        sid = f"recording-{n}"
        c.execute("UPDATE sessions SET session_id = ? WHERE id = ?", (sid, n))
    return sid


def exists(session_id: str | None) -> bool:
    if not (session_id and _ID_RE.match(session_id)):
        return False
    with db() as c:
        return c.execute("SELECT 1 FROM sessions WHERE session_id = ?", (session_id,)).fetchone() is not None


def read_meta(session_id: str) -> dict:
    with db() as c:
        row = c.execute("SELECT meta FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
    if not row:
        raise KeyError(session_id)
    return json.loads(row["meta"])


def write_meta(session_id: str, meta: dict) -> None:
    with db() as c:
        c.execute("UPDATE sessions SET meta = ? WHERE session_id = ?",
                  (json.dumps(meta, ensure_ascii=False), session_id))


def update_meta(session_id: str, **changes) -> dict:
    with db() as c:
        # FOR UPDATE: two background jobs changing the same recording wait for each other
        row = c.execute(
            "SELECT meta FROM sessions WHERE session_id = ?" + (" FOR UPDATE" if PG else ""), (session_id,)
        ).fetchone()
        if not row:
            raise KeyError(session_id)
        meta = json.loads(row["meta"])
        meta.update(changes)
        c.execute("UPDATE sessions SET meta = ? WHERE session_id = ?",
                  (json.dumps(meta, ensure_ascii=False), session_id))
    return meta


# ---------- documents: "transcript", "minutes", "speakers" ----------

def get_doc(session_id: str, name: str):
    with db() as c:
        row = c.execute("SELECT data FROM session_docs WHERE session_id = ? AND name = ?",
                        (session_id, name)).fetchone()
    return json.loads(row["data"]) if row else None


def put_doc(session_id: str, name: str, data) -> None:
    with db() as c:
        if c.execute("SELECT 1 FROM sessions WHERE session_id = ?", (session_id,)).fetchone() is None:
            raise KeyError(session_id)  # the recording was deleted meanwhile: do not bring its data back
        c.execute(
            """INSERT INTO session_docs (session_id, name, data, updated_at) VALUES (?, ?, ?, ?)
               ON CONFLICT (session_id, name) DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at""",
            (session_id, name, json.dumps(data, ensure_ascii=False), _now()),
        )


def has_doc(session_id: str, name: str) -> bool:
    with db() as c:
        return c.execute("SELECT 1 FROM session_docs WHERE session_id = ? AND name = ?",
                         (session_id, name)).fetchone() is not None


# ---------- deleting ----------

def delete_session(session_id: str) -> None:
    """Removes everything stored for a recording: its database rows and any leftover audio."""
    with db() as c:
        c.execute("DELETE FROM session_docs WHERE session_id = ?", (session_id,))
        c.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
    shutil.rmtree(session_dir(session_id), ignore_errors=True)