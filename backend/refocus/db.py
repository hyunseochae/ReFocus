"""SQLite storage (SPEC 9.2 데이터 모델). One connection, one writer.

All `*_ms` columns are monotonic milliseconds relative to the session's monotonic origin,
so wall-clock adjustments cannot move a range. File bytes live outside the DB; `clip.path`
is a bare file name that never leaves the backend.

Schema 2 (DECISION DEC-048): a recording, its transcript, its job and its note belong to a
*session* — one recording of the whole session — where schema 1 gave each drowsiness event
a clip of its own. A schema-1 database is taken over in place: the event-owned tables are
set aside under `legacy_v1_*` names for the storage layer to delete (files first), and the
session and event history stays.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

SCHEMA_VERSION = 2
LEGACY_V1_TABLES = ("note", "job", "segment", "clip")  # owned by events in schema 1
# Columns added to tables that already exist in a schema-1 database.
ADDED_COLUMNS = {
    "session": (
        ("title", "TEXT"),
        ("seen", "INTEGER NOT NULL DEFAULT 0"),
        ("deleting", "INTEGER NOT NULL DEFAULT 0"),
        ("purged", "INTEGER NOT NULL DEFAULT 0"),
    ),
    "event": (("onset_ms", "INTEGER"),),
}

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
  buffer_min INTEGER NOT NULL DEFAULT 0,  -- schema 1 ring length; unused since schema 2, written as 0
  simulated INTEGER NOT NULL DEFAULT 0,
  last_alive_ms INTEGER NOT NULL DEFAULT 0,
  title TEXT, seen INTEGER NOT NULL DEFAULT 0,  -- of the session's note
  deleting INTEGER NOT NULL DEFAULT 0,  -- its recording / transcript / note are being removed
  purged INTEGER NOT NULL DEFAULT 0  -- they were removed; the history record is kept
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
  title TEXT, seen INTEGER NOT NULL DEFAULT 0,  -- schema 1 leftovers (the note was the event's)
  incomplete INTEGER NOT NULL DEFAULT 0, deleting INTEGER NOT NULL DEFAULT 0,
  purged INTEGER NOT NULL DEFAULT 0,  -- schema 1 leftover
  onset_ms INTEGER  -- when the sign that was confirmed at detected_ms began (NULL: unknown)
);
-- At most one open event per session (FR-14).
CREATE UNIQUE INDEX IF NOT EXISTS one_open_event ON event(sid) WHERE closed_ms IS NULL;

CREATE TABLE IF NOT EXISTS alert (
  eid TEXT NOT NULL REFERENCES event(eid) ON DELETE CASCADE, stage TEXT NOT NULL,
  attempted_ms INTEGER, provider_status TEXT NOT NULL,
  UNIQUE (eid, stage)
);

-- The recording of one whole session (DEC-048). While the session runs the samples are in
-- `<path>.part` and `sealed` is 0; samples / gaps are checkpointed every few seconds so an
-- unclean stop can still be sealed. `partial` marks a recording sealed that way.
CREATE TABLE IF NOT EXISTS clip (
  cid TEXT PRIMARY KEY, sid TEXT NOT NULL UNIQUE REFERENCES session(sid) ON DELETE CASCADE,
  path TEXT NOT NULL, start_ms INTEGER NOT NULL DEFAULT 0, samples INTEGER NOT NULL DEFAULT 0,
  gaps TEXT NOT NULL DEFAULT '[]', sha256 TEXT, bytes INTEGER NOT NULL DEFAULT 0,
  sealed INTEGER NOT NULL DEFAULT 0, partial INTEGER NOT NULL DEFAULT 0, created_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS segment (
  seg_id TEXT PRIMARY KEY, cid TEXT NOT NULL REFERENCES clip(cid) ON DELETE CASCADE,
  t0 INTEGER NOT NULL, t1 INTEGER NOT NULL, text TEXT NOT NULL, flag TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS segment_by_clip ON segment(cid, t0);

CREATE TABLE IF NOT EXISTS job (
  jid TEXT PRIMARY KEY, sid TEXT NOT NULL REFERENCES session(sid) ON DELETE CASCADE,
  phase TEXT NOT NULL, failed_stage TEXT, attempt INTEGER NOT NULL DEFAULT 0,
  error_code TEXT, revision INTEGER NOT NULL DEFAULT 1, variant TEXT,
  transcribed INTEGER NOT NULL DEFAULT 0, auto_retries INTEGER NOT NULL DEFAULT 0,
  retry_at_utc TEXT, created_utc TEXT NOT NULL, updated_utc TEXT NOT NULL,
  UNIQUE (sid, revision)
);

CREATE TABLE IF NOT EXISTS note (
  sid TEXT PRIMARY KEY REFERENCES session(sid) ON DELETE CASCADE,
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
            self.migrated_from: int | None = self._set_aside_schema_1()
            self._conn.executescript(SCHEMA)
            self._add_missing_columns()
            self._conn.execute(
                "INSERT INTO meta(key, value) VALUES ('schema_version', ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(SCHEMA_VERSION),),
            )

    # -- schema 1 -> 2 -----------------------------------------------------------------
    def _tables(self) -> set[str]:
        return {r[0] for r in self._conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}

    def _columns(self, table: str) -> set[str]:
        return {r[1] for r in self._conn.execute(f"PRAGMA table_info({table})")}

    def _set_aside_schema_1(self) -> int | None:
        """Renames the event-owned tables of a schema-1 database out of the way, so the
        schema-2 tables can be created under the real names. Returns 1 when it did.
        Nothing is deleted here: the storage layer removes the files and then these tables."""
        tables = self._tables()
        if "clip" not in tables or "eid" not in self._columns("clip"):
            return None
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            for name in LEGACY_V1_TABLES:
                if name in tables and f"legacy_v1_{name}" not in tables:
                    self._conn.execute(f"ALTER TABLE {name} RENAME TO legacy_v1_{name}")
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        return 1

    def _add_missing_columns(self) -> None:
        for table, columns in ADDED_COLUMNS.items():
            have = self._columns(table)
            for name, decl in columns:
                if name not in have:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")

    def legacy_tables(self) -> list[str]:
        """Schema-1 tables still waiting to be removed (empty once the storage layer is done)."""
        with self._lock:
            return sorted(t for t in self._tables() if t.startswith("legacy_v1_"))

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
