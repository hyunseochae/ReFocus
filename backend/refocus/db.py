"""SQLite storage (SPEC 9.2 데이터 모델). One connection, one writer.

All `*_ms` columns are monotonic milliseconds relative to the session's monotonic origin,
so wall-clock adjustments cannot move a range. File bytes live outside the DB; `clip.path`
is a bare file name that never leaves the backend.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS baseline (
  device_id TEXT PRIMARY KEY, device_name TEXT, ear_open REAL NOT NULL, pitch_deg REAL NOT NULL,
  yaw_deg REAL NOT NULL, valid_ratio REAL NOT NULL, calibrated_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS session (
  sid TEXT PRIMARY KEY, start_utc TEXT NOT NULL, end_utc TEXT,
  status TEXT NOT NULL CHECK (status IN ('active','stopped','interrupted')),
  recording TEXT NOT NULL CHECK (recording IN ('permitted','denied','unknown')),
  buffer_min INTEGER NOT NULL, simulated INTEGER NOT NULL DEFAULT 0,
  last_alive_ms INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_session ON session(status) WHERE status = 'active';

CREATE TABLE IF NOT EXISTS interval (
  id INTEGER PRIMARY KEY AUTOINCREMENT, sid TEXT NOT NULL REFERENCES session(sid) ON DELETE CASCADE,
  begin_ms INTEGER NOT NULL, end_ms INTEGER
);

CREATE TABLE IF NOT EXISTS consent (
  id INTEGER PRIMARY KEY AUTOINCREMENT, sid TEXT NOT NULL REFERENCES session(sid) ON DELETE CASCADE,
  permission TEXT NOT NULL CHECK (permission IN ('recording','external_summary')),
  granted_at TEXT NOT NULL, revoked_at TEXT
);

CREATE TABLE IF NOT EXISTS event (
  eid TEXT PRIMARY KEY, sid TEXT NOT NULL REFERENCES session(sid) ON DELETE CASCADE,
  detected_ms INTEGER NOT NULL, closed_ms INTEGER,
  reason TEXT NOT NULL, reaction TEXT,
  title TEXT, seen INTEGER NOT NULL DEFAULT 0,
  incomplete INTEGER NOT NULL DEFAULT 0, deleting INTEGER NOT NULL DEFAULT 0,
  purged INTEGER NOT NULL DEFAULT 0  -- recording / transcript / note removed, history kept
);
-- At most one open event per session (FR-14).
CREATE UNIQUE INDEX IF NOT EXISTS one_open_event ON event(sid) WHERE closed_ms IS NULL;

CREATE TABLE IF NOT EXISTS alert (
  eid TEXT NOT NULL REFERENCES event(eid) ON DELETE CASCADE, stage TEXT NOT NULL,
  attempted_ms INTEGER, provider_status TEXT NOT NULL,
  UNIQUE (eid, stage)
);

CREATE TABLE IF NOT EXISTS clip (
  cid TEXT PRIMARY KEY, eid TEXT NOT NULL UNIQUE REFERENCES event(eid) ON DELETE CASCADE,
  path TEXT NOT NULL, start_ms INTEGER NOT NULL, samples INTEGER NOT NULL, gaps TEXT NOT NULL,
  detected_at_ms INTEGER NOT NULL, sha256 TEXT NOT NULL, bytes INTEGER NOT NULL,
  partial INTEGER NOT NULL DEFAULT 0, created_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS segment (
  seg_id TEXT PRIMARY KEY, cid TEXT NOT NULL REFERENCES clip(cid) ON DELETE CASCADE,
  t0 INTEGER NOT NULL, t1 INTEGER NOT NULL, text TEXT NOT NULL, flag TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS job (
  jid TEXT PRIMARY KEY, eid TEXT NOT NULL REFERENCES event(eid) ON DELETE CASCADE,
  phase TEXT NOT NULL, failed_stage TEXT, attempt INTEGER NOT NULL DEFAULT 0,
  error_code TEXT, revision INTEGER NOT NULL DEFAULT 1, variant TEXT,
  transcribed INTEGER NOT NULL DEFAULT 0, auto_retries INTEGER NOT NULL DEFAULT 0,
  retry_at_utc TEXT, created_utc TEXT NOT NULL, updated_utc TEXT NOT NULL,
  UNIQUE (eid, revision)
);

CREATE TABLE IF NOT EXISTS note (
  eid TEXT PRIMARY KEY REFERENCES event(eid) ON DELETE CASCADE,
  json TEXT NOT NULL, model TEXT NOT NULL, hidden_count INTEGER NOT NULL DEFAULT 0, created_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS usage (
  month TEXT PRIMARY KEY, requests INTEGER NOT NULL DEFAULT 0, input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0, cost_usd REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS pending_delete (path TEXT PRIMARY KEY, since_utc TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS mobile_test (
  test_id TEXT PRIMARY KEY, sent_utc TEXT NOT NULL, request_ok INTEGER NOT NULL,
  provider_status TEXT NOT NULL, request_id TEXT, simulated INTEGER NOT NULL DEFAULT 0
);

-- Human observation of a real device, kept apart from API results (FR-17).
CREATE TABLE IF NOT EXISTS observation (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL CHECK (kind IN ('button_test','real_detection')),
  test_id TEXT, eid TEXT, recorded_utc TEXT NOT NULL, displayed_on TEXT NOT NULL, vibration INTEGER NOT NULL,
  device_model TEXT NOT NULL, iphone_locked INTEGER NOT NULL, watch_worn INTEGER, focus_mode INTEGER NOT NULL, memo TEXT
);

CREATE TABLE IF NOT EXISTS command (command_id TEXT PRIMARY KEY, eid TEXT NOT NULL, result TEXT NOT NULL);
"""


class Database:
    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._depth = 0
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)
            self._conn.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),)
            )

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """Single transaction; nested use joins the outer one."""
        with self._lock:
            outer = self._depth == 0
            if outer:
                self._conn.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self._conn
            except BaseException:
                self._depth -= 1
                if outer:
                    self._conn.execute("ROLLBACK")
                raise
            else:
                self._depth -= 1
                if outer:
                    self._conn.execute("COMMIT")

    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def all(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def one(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def scalar(self, sql: str, params: tuple | dict = ()) -> Any:
        row = self.one(sql, params)
        return row[0] if row is not None else None

    # -- settings ----------------------------------------------------------------------
    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.one("SELECT value FROM settings WHERE key = ?", (key,))
        return json.loads(row["value"]) if row else default

    def set_setting(self, key: str, value: Any) -> None:
        self.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )

    def checkpoint(self) -> None:
        with self._lock:
            try:
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass

    def close(self) -> None:
        with self._lock:
            self.checkpoint()
            self._conn.close()
