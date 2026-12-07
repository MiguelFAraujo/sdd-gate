"""SQLite durable storage implementing the 5 Always-On blocks."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

DEFAULT_DB_PATH = Path.home() / ".hermes" / "sdd_gate.db"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    project_name TEXT NOT NULL,
    repo_path TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'app',
    status TEXT NOT NULL DEFAULT 'PENDING_ANSWERS',
    current_step INTEGER NOT NULL DEFAULT 1,
    answers_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    approved_at TEXT
);

CREATE TABLE IF NOT EXISTS inbox_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key TEXT UNIQUE NOT NULL,
    event_type TEXT NOT NULL,
    session_id TEXT,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    processed_at TEXT
);

CREATE TABLE IF NOT EXISTS timers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    timer_type TEXT NOT NULL,
    fire_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'scheduled',
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    fired_at TEXT
);

CREATE TABLE IF NOT EXISTS outbox_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key TEXT UNIQUE NOT NULL,
    chat_id TEXT NOT NULL,
    text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT NOT NULL,
    sent_at TEXT
);

CREATE TABLE IF NOT EXISTS project_registry (
    repo_path TEXT PRIMARY KEY,
    project_name TEXT NOT NULL,
    host TEXT NOT NULL DEFAULT 'idt-lab',
    github_url TEXT,
    has_spec INTEGER NOT NULL DEFAULT 0,
    has_tasks INTEGER NOT NULL DEFAULT 0,
    has_gitignore INTEGER NOT NULL DEFAULT 0,
    sdd_status TEXT NOT NULL DEFAULT 'UNKNOWN',
    last_audited_at TEXT NOT NULL
);
"""


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def utc_future_iso(hours: float) -> str:
    """Return UTC timestamp offset by hours."""
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


@contextmanager
def connect(db_path: Path = DEFAULT_DB_PATH) -> Iterator[sqlite3.Connection]:
    """Open SQLite connection with WAL mode and ensure schema exists."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.executescript(SCHEMA_SQL)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def new_session_id() -> str:
    """Generate short human-friendly SDD session identifier."""
    return f"SDD-{uuid.uuid4().hex[:6].upper()}"


def record_inbox_event(
    conn: sqlite3.Connection,
    event_type: str,
    payload: dict[str, Any],
    session_id: str | None = None,
    idempotency_key: str | None = None,
) -> bool:
    """Insert an idempotent event into the durable Event Inbox."""
    key = idempotency_key or f"{event_type}:{session_id or 'global'}:{uuid.uuid4().hex[:10]}"
    now = utc_now_iso()
    cur = conn.execute(
        """
        INSERT OR IGNORE INTO inbox_events (
            idempotency_key, event_type, session_id, payload_json, status, created_at, processed_at
        ) VALUES (?, ?, ?, ?, 'processed', ?, ?)
        """,
        (key, event_type, session_id, json.dumps(payload, ensure_ascii=False), now, now),
    )
    return cur.rowcount > 0


def schedule_timer(
    conn: sqlite3.Connection,
    session_id: str,
    timer_type: str,
    delay_hours: float = 6.0,
    payload: dict[str, Any] | None = None,
) -> int:
    """Schedule a follow-up timer without polling."""
    now = utc_now_iso()
    fire_at = utc_future_iso(delay_hours)
    cur = conn.execute(
        """
        INSERT INTO timers (session_id, timer_type, fire_at, status, payload_json, created_at)
        VALUES (?, ?, ?, 'scheduled', ?, ?)
        """,
        (session_id, timer_type, fire_at, json.dumps(payload or {}, ensure_ascii=False), now),
    )
    return int(cur.lastrowid)


def cancel_session_timers(conn: sqlite3.Connection, session_id: str) -> None:
    """Cancel pending timers once a session is answered or approved."""
    conn.execute(
        "UPDATE timers SET status='cancelled' WHERE session_id=? AND status='scheduled'",
        (session_id,),
    )


def enqueue_outbox(
    conn: sqlite3.Connection,
    chat_id: str,
    text: str,
    idempotency_key: str | None = None,
) -> int | None:
    """Queue a Telegram outbox message idempotently."""
    key = idempotency_key or f"outbox:{uuid.uuid4().hex[:12]}"
    cur = conn.execute(
        """
        INSERT OR IGNORE INTO outbox_messages (idempotency_key, chat_id, text, status, created_at)
        VALUES (?, ?, ?, 'pending', ?)
        """,
        (key, chat_id, text, utc_now_iso()),
    )
    return int(cur.lastrowid) if cur.rowcount > 0 else None
