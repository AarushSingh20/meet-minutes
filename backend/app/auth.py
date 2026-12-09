"""Google sign-in, our own login tokens, and the users / recordings tables.

Flow: the extension gets a Google ID token -> POST /auth/google -> we verify it with Google's
public keys -> we create/update the user and hand back OUR OWN random token. The extension sends
that token with every request. The database (Postgres or SQLite) is chosen in db.py.
"""
import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Header, HTTPException

from .db import BIGINT, PK, db

TOKEN_DAYS = 30
# Public value (not a secret). Override with GOOGLE_CLIENT_ID in .env if you ever change it.
DEFAULT_CLIENT_ID = "194580610061-pb5gc28k2qjdqi2quv1fju0kq149d385.apps.googleusercontent.com"


def client_id() -> str:
    return os.getenv("GOOGLE_CLIENT_ID", DEFAULT_CLIENT_ID)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def init_db() -> None:
    statements = [
        f"""CREATE TABLE IF NOT EXISTS users (
                id {PK},
                google_sub TEXT UNIQUE NOT NULL,
                email TEXT NOT NULL,
                name TEXT,
                picture TEXT,
                created_at TEXT NOT NULL,
                last_login TEXT NOT NULL
            )""",
        f"""CREATE TABLE IF NOT EXISTS tokens (
                token_hash TEXT PRIMARY KEY,
                user_id {BIGINT} NOT NULL REFERENCES users(id),
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            )""",
        f"""CREATE TABLE IF NOT EXISTS recordings (
                session_id TEXT PRIMARY KEY,
                user_id {BIGINT} NOT NULL REFERENCES users(id),
                created_at TEXT NOT NULL
            )""",
        "CREATE INDEX IF NOT EXISTS recordings_user ON recordings(user_id, created_at)",
    ]
    with db() as c:
        for sql in statements:
            c.execute(sql)


init_db()


# ---------- Google ----------

def verify_google(id_token_str: str, nonce: str | None = None) -> dict:
    """Checks the Google ID token (signature, expiry, audience = our client id). Raises ValueError."""
    from google.auth.transport import requests as grequests
    from google.oauth2 import id_token as gid

    info = gid.verify_oauth2_token(id_token_str, grequests.Request(), client_id(), clock_skew_in_seconds=10)
    if not info.get("email_verified"):
        raise ValueError("Google account email is not verified")
    if not nonce or info.get("nonce") != nonce:
        raise ValueError("sign-in nonce mismatch")
    return info


# ---------- users and tokens ----------

def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def upsert_user(info: dict) -> dict:
    now = _now().isoformat()
    with db() as c:
        c.execute(
            """INSERT INTO users (google_sub, email, name, picture, created_at, last_login)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(google_sub) DO UPDATE SET
                 email=excluded.email, name=excluded.name, picture=excluded.picture, last_login=excluded.last_login""",
            (info["sub"], info["email"], info.get("name"), info.get("picture"), now, now),
        )
        row = c.execute("SELECT * FROM users WHERE google_sub = ?", (info["sub"],)).fetchone()
    return dict(row)


def create_token(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = _now()
    with db() as c:
        c.execute(
            "INSERT INTO tokens (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (_hash(token), user_id, now.isoformat(), (now + timedelta(days=TOKEN_DAYS)).isoformat()),
        )
        c.execute("DELETE FROM tokens WHERE expires_at < ?", (now.isoformat(),))  # tidy up old ones
    return token


def user_for_token(token: str | None) -> dict | None:
    if not token:
        return None
    with db() as c:
        row = c.execute(
            """SELECT u.* FROM tokens t JOIN users u ON u.id = t.user_id
               WHERE t.token_hash = ? AND t.expires_at > ?""",
            (_hash(token), _now().isoformat()),
        ).fetchone()
    return dict(row) if row else None


def delete_token(token: str | None) -> None:
    if token:
        with db() as c:
            c.execute("DELETE FROM tokens WHERE token_hash = ?", (_hash(token),))


def public_user(u: dict) -> dict:
    return {"name": u.get("name"), "email": u["email"], "picture": u.get("picture")}


# ---------- FastAPI dependency ----------

def bearer(authorization: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def current_user(authorization: str | None = Header(default=None)) -> dict:
    user = user_for_token(bearer(authorization))
    if not user:
        raise HTTPException(401, "Please sign in from the extension")
    return user


# ---------- recordings (who owns what) ----------

def add_recording(user_id: int, session_id: str) -> None:
    with db() as c:
        c.execute(
            "INSERT INTO recordings (session_id, user_id, created_at) VALUES (?, ?, ?) ON CONFLICT (session_id) DO NOTHING",
            (session_id, user_id, _now().isoformat()),
        )


def owns(user_id: int, session_id: str) -> bool:
    with db() as c:
        row = c.execute(
            "SELECT 1 FROM recordings WHERE session_id = ? AND user_id = ?", (session_id, user_id)
        ).fetchone()
    return row is not None


def user_recording_ids(user_id: int, limit: int = 20) -> list[str]:
    with db() as c:
        rows = c.execute(
            "SELECT session_id FROM recordings WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [r["session_id"] for r in rows]


def count_since(user_id: int, iso_from: str) -> int:
    with db() as c:
        row = c.execute(
            "SELECT COUNT(*) AS n FROM recordings WHERE user_id = ? AND created_at >= ?", (user_id, iso_from)
        ).fetchone()
    return int(row["n"])



# ---------- deleting ----------

def remove_recording(session_id: str) -> None:
    with db() as c:
        c.execute("DELETE FROM recordings WHERE session_id = ?", (session_id,))


def all_recording_ids(user_id: int) -> list[str]:
    with db() as c:
        rows = c.execute("SELECT session_id FROM recordings WHERE user_id = ?", (user_id,)).fetchall()
    return [r["session_id"] for r in rows]


def delete_user(user_id: int) -> None:
    """Deletes the account row, its login tokens and its recording list."""
    with db() as c:
        c.execute("DELETE FROM tokens WHERE user_id = ?", (user_id,))
        c.execute("DELETE FROM recordings WHERE user_id = ?", (user_id,))
        c.execute("DELETE FROM users WHERE id = ?", (user_id,))