"""SQLite storage for customer keys, usage and idempotent replays.

Raw keys are shown once and never stored: only their SHA-256 hash and a
short prefix (to tell keys apart in listings) are kept.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

KEY_PREFIX = "pk_"

SCHEMA = """
CREATE TABLE IF NOT EXISTS keys (
    id INTEGER PRIMARY KEY,
    prefix TEXT NOT NULL,
    hash TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    plan TEXT NOT NULL,
    created_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY,
    key_id INTEGER NOT NULL REFERENCES keys(id),
    endpoint TEXT NOT NULL,
    ts REAL NOT NULL,
    month TEXT NOT NULL,
    status TEXT NOT NULL,
    counted INTEGER NOT NULL,
    tokens_in INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS usage_key_month ON usage(key_id, month);
CREATE INDEX IF NOT EXISTS usage_key_ts ON usage(key_id, ts);
CREATE TABLE IF NOT EXISTS idempotency (
    key_id INTEGER NOT NULL,
    idem_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status INTEGER NOT NULL,
    body TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (key_id, idem_key)
);
"""


def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def month_of(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m")


def next_month_start(ts: float) -> str:
    now = datetime.fromtimestamp(ts, timezone.utc)
    year, month = (now.year + 1, 1) if now.month == 12 else (now.year, now.month + 1)
    return f"{year:04d}-{month:02d}-01"


@dataclass
class Key:
    id: int
    prefix: str
    name: str
    email: str
    plan: str
    created_at: str
    revoked_at: str | None

    @property
    def active(self) -> bool:
        return self.revoked_at is None


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        with self.lock:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    # keys -----------------------------------------------------------------

    def create_key(self, name: str, plan: str, email: str = "") -> tuple[str, Key]:
        raw = KEY_PREFIX + secrets.token_urlsafe(24)
        created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO keys (prefix, hash, name, email, plan, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (raw[:10], hash_key(raw), name, email, plan, created),
            )
        return raw, self.get_key(cur.lastrowid)

    def _key(self, row: sqlite3.Row | None) -> Key | None:
        if row is None:
            return None
        return Key(row["id"], row["prefix"], row["name"], row["email"], row["plan"],
                   row["created_at"], row["revoked_at"])

    def get_key(self, key_id: int) -> Key | None:
        with self.lock:
            row = self.db.execute("SELECT * FROM keys WHERE id = ?", (key_id,)).fetchone()
        return self._key(row)

    def find_key(self, raw: str) -> Key | None:
        if not raw.startswith(KEY_PREFIX):
            return None
        with self.lock:
            row = self.db.execute("SELECT * FROM keys WHERE hash = ?", (hash_key(raw),)).fetchone()
        return self._key(row)

    def find_by_prefix(self, prefix: str) -> list[Key]:
        with self.lock:
            rows = self.db.execute("SELECT * FROM keys WHERE prefix LIKE ? ORDER BY id",
                                   (prefix.replace("%", "") + "%",)).fetchall()
        return [self._key(r) for r in rows]

    def list_keys(self) -> list[Key]:
        with self.lock:
            rows = self.db.execute("SELECT * FROM keys ORDER BY id").fetchall()
        return [self._key(r) for r in rows]

    def revoke(self, key_id: int) -> None:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.lock:
            self.db.execute("UPDATE keys SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL", (stamp, key_id))

    def set_plan(self, key_id: int, plan: str) -> None:
        with self.lock:
            self.db.execute("UPDATE keys SET plan = ? WHERE id = ?", (plan, key_id))

    # usage ----------------------------------------------------------------

    def counted_in_month(self, key_id: int, month: str) -> int:
        with self.lock:
            return self.db.execute(
                "SELECT COUNT(*) FROM usage WHERE key_id = ? AND month = ? AND counted = 1",
                (key_id, month),
            ).fetchone()[0]

    def calls_since(self, key_id: int, since: float) -> int:
        with self.lock:
            return self.db.execute(
                "SELECT COUNT(*) FROM usage WHERE key_id = ? AND ts >= ?", (key_id, since)
            ).fetchone()[0]

    def oldest_call_since(self, key_id: int, since: float) -> float | None:
        with self.lock:
            return self.db.execute(
                "SELECT MIN(ts) FROM usage WHERE key_id = ? AND ts >= ?", (key_id, since)
            ).fetchone()[0]

    def tokens_in_month(self, month: str) -> int:
        with self.lock:
            return self.db.execute(
                "SELECT COALESCE(SUM(tokens_in + tokens_out), 0) FROM usage WHERE month = ?", (month,)
            ).fetchone()[0]

    def start_call(self, key_id: int, endpoint: str, ts: float | None = None) -> int:
        """Reserve one request in the quota before the model is called."""
        ts = time.time() if ts is None else ts
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO usage (key_id, endpoint, ts, month, status, counted) VALUES (?, ?, ?, ?, 'pending', 1)",
                (key_id, endpoint, ts, month_of(ts)),
            )
        return cur.lastrowid

    def finish_call(self, call_id: int, status: str, counted: bool,
                    tokens_in: int = 0, tokens_out: int = 0, latency_ms: int = 0) -> None:
        with self.lock:
            self.db.execute(
                "UPDATE usage SET status = ?, counted = ?, tokens_in = ?, tokens_out = ?, latency_ms = ? WHERE id = ?",
                (status, int(counted), tokens_in, tokens_out, latency_ms, call_id),
            )

    def recent_calls(self, key_id: int, limit: int = 10) -> list[dict]:
        with self.lock:
            rows = self.db.execute(
                "SELECT endpoint, ts, status, counted, latency_ms FROM usage WHERE key_id = ? ORDER BY id DESC LIMIT ?",
                (key_id, limit),
            ).fetchall()
        return [
            {
                "endpoint": r["endpoint"],
                "at": datetime.fromtimestamp(r["ts"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "status": r["status"],
                "charged": bool(r["counted"]),
                "latency_ms": r["latency_ms"],
            }
            for r in rows
        ]

    def endpoint_counts(self, key_id: int, month: str) -> dict[str, int]:
        with self.lock:
            rows = self.db.execute(
                "SELECT endpoint, COUNT(*) AS n FROM usage WHERE key_id = ? AND month = ? AND counted = 1 "
                "GROUP BY endpoint ORDER BY endpoint",
                (key_id, month),
            ).fetchall()
        return {r["endpoint"]: r["n"] for r in rows}

    def report(self, month: str) -> list[dict]:
        with self.lock:
            rows = self.db.execute(
                """
                SELECT k.prefix, k.name, k.email, k.plan, k.revoked_at,
                       COALESCE(SUM(CASE WHEN u.counted = 1 THEN 1 ELSE 0 END), 0) AS charged,
                       COALESCE(SUM(CASE WHEN u.counted = 0 THEN 1 ELSE 0 END), 0) AS not_charged,
                       COALESCE(SUM(u.tokens_in), 0) AS tokens_in,
                       COALESCE(SUM(u.tokens_out), 0) AS tokens_out
                FROM keys k LEFT JOIN usage u ON u.key_id = k.id AND u.month = ?
                GROUP BY k.id ORDER BY charged DESC, k.id
                """,
                (month,),
            ).fetchall()
        return [dict(r) for r in rows]

    # idempotency ----------------------------------------------------------

    def get_replay(self, key_id: int, idem_key: str) -> sqlite3.Row | None:
        with self.lock:
            return self.db.execute(
                "SELECT * FROM idempotency WHERE key_id = ? AND idem_key = ?", (key_id, idem_key)
            ).fetchone()

    def save_replay(self, key_id: int, idem_key: str, request_hash: str, status: int, body: str) -> None:
        with self.lock:
            self.db.execute(
                "INSERT OR REPLACE INTO idempotency VALUES (?, ?, ?, ?, ?, ?)",
                (key_id, idem_key, request_hash, status, body, time.time()),
            )
