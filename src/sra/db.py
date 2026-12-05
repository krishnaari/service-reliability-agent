"""Database access. SQLite locally; the same SQL runs on the cloud database."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .config import DB_PATH, SQL_DIR

SCHEMA_FILES = ["01_core_tables.sql", "02_eval_tables.sql", "03_views.sql"]


def connect(path: Path = DB_PATH) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def create_schema(con: sqlite3.Connection) -> None:
    for name in SCHEMA_FILES:
        con.executescript((SQL_DIR / name).read_text())
    con.commit()


def query(con: sqlite3.Connection, sql: str, params: tuple | dict = ()) -> list[dict]:
    return [dict(r) for r in con.execute(sql, params).fetchall()]


@contextmanager
def session(path: Path = DB_PATH) -> Iterator[sqlite3.Connection]:
    con = connect(path)
    try:
        yield con
    finally:
        con.close()
