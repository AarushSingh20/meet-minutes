"""The one place that knows how to talk to the database.

DATABASE_URL set (Supabase Postgres)  -> Postgres.
Not set                               -> a local SQLite file (data/app.db), so development needs no setup.
Write SQL with ? placeholders; they are converted for Postgres.
"""
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
PG = DATABASE_URL.startswith(("postgres://", "postgresql://"))
SQLITE_PATH = Path(os.getenv("DATA_DIR", "data")).resolve() / "app.db"


class _Conn:
    def __init__(self, raw):
        self.raw = raw

    def execute(self, sql: str, params: tuple = ()):
        return self.raw.execute(sql.replace("?", "%s") if PG else sql, params)


_pool = None


def _get_pool():
    global _pool
    if _pool is None:
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        # prepare_threshold=None: works with Supabase's pooler as well as a direct connection
        _pool = ConnectionPool(
            DATABASE_URL, min_size=1, max_size=5, open=True,
            kwargs={"row_factory": dict_row, "prepare_threshold": None},
        )
    return _pool


@contextmanager
def db():
    if PG:
        with _get_pool().connection() as raw:  # commits on success, rolls back on error
            yield _Conn(raw)
        return
    SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
    raw = sqlite3.connect(SQLITE_PATH, timeout=10)
    raw.row_factory = sqlite3.Row
    try:
        yield _Conn(raw)
        raw.commit()
    finally:
        raw.close()


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


# Column types that differ between the two databases.
PK = "BIGSERIAL PRIMARY KEY" if PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
BIGINT = "BIGINT" if PG else "INTEGER"