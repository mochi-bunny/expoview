"""SQLite connection and migrations."""

import sqlite3
from pathlib import Path

MIGRATIONS = Path(__file__).parent / "migrations"


def connect(path: str = ":memory:") -> sqlite3.Connection:
    """Open the database and bring its tables up to date."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> int:
    """Apply new migration files in name order and return how many ran."""
    done = conn.execute("PRAGMA user_version").fetchone()[0]
    files = sorted(MIGRATIONS.glob("*.sql"))
    for number, file in enumerate(files[done:], start=done + 1):
        conn.executescript(file.read_text(encoding="utf-8"))
        conn.execute(f"PRAGMA user_version = {number}")
    return len(files) - done
