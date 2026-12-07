"""Telegram Outbox dispatcher reading runtime credentials from Hermes .env."""

from __future__ import annotations

import json
import os
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from .db import utc_now_iso

DEFAULT_ENV_PATH = Path.home() / ".hermes" / ".env"
DEFAULT_CHAT_ID = "1008088231"


def load_telegram_config(env_path: Path = DEFAULT_ENV_PATH) -> tuple[str | None, str]:
    """Load TELEGRAM_BOT_TOKEN and TELEGRAM_HOME_CHANNEL from env or .env file."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("TELEGRAM_TOKEN")
    chat_id = os.environ.get("TELEGRAM_HOME_CHANNEL") or os.environ.get("TELEGRAM_CHAT_ID")

    if env_path.exists():
        for raw in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if not token and k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_TOKEN"):
                token = v
            if not chat_id and k in ("TELEGRAM_HOME_CHANNEL", "TELEGRAM_CHAT_ID", "TELEGRAM_ALLOWED_USERS"):
                chat_id = v.split(",")[0].strip()

    return token, chat_id or DEFAULT_CHAT_ID


def send_telegram_http(token: str, chat_id: str, text: str, timeout: float = 12.0) -> tuple[bool, str]:
    """Send a Telegram message via Bot API using stdlib urllib."""
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps(
        {
            "chat_id": chat_id,
            "text": text[:4000],
            "disable_web_page_preview": True,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            data = json.loads(body)
            if data.get("ok"):
                return True, "ok"
            return False, body
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return False, str(exc)


def flush_outbox(
    conn: sqlite3.Connection,
    env_path: Path = DEFAULT_ENV_PATH,
    sender: Callable[[str, str, str], tuple[bool, str]] = send_telegram_http,
) -> dict[str, int]:
    """Attempt delivery for all pending outbox messages."""
    token, _ = load_telegram_config(env_path)
    rows = conn.execute(
        "SELECT id, chat_id, text FROM outbox_messages WHERE status='pending' ORDER BY id ASC"
    ).fetchall()

    stats = {"queued": len(rows), "sent": 0, "failed": 0, "skipped_no_token": 0}
    if not rows:
        return stats
    if not token:
        stats["skipped_no_token"] = len(rows)
        return stats

    for row in rows:
        ok, info = sender(token, row["chat_id"], row["text"])
        if ok:
            conn.execute(
                "UPDATE outbox_messages SET status='sent', attempts=attempts+1, sent_at=? WHERE id=?",
                (utc_now_iso(), row["id"]),
            )
            stats["sent"] += 1
        else:
            conn.execute(
                "UPDATE outbox_messages SET attempts=attempts+1, last_error=? WHERE id=?",
                (info[:500], row["id"]),
            )
            stats["failed"] += 1
    return stats
