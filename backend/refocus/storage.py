"""Local data lifecycle (FR-31, FR-33, FR-35): quota, retention, deletion, crash recovery.

- Before a write: free space >= 500 MB and user data <= 2 GB, otherwise audio is not kept
  (detection continues) — recent notes are never evicted to make room.
- Retention 1 / 7 / 30 days removes expired recordings, transcripts and notes only.
- Deletion: mark -> cancel jobs -> remove files -> verify -> clean DB. A locked file stays
  queued and is retried; nothing goes through the recycle bin. Deleting one item removes
  its recording, transcript and note; the history record goes with its session.
Called under the orchestrator lock.
"""

from __future__ import annotations

import logging
import os
import shutil
from datetime import timedelta
from pathlib import Path

from . import config
from .audio_ring import file_sha256
from .clock import Clock, iso, parse_iso
from .config import Paths
from .db import Database

log = logging.getLogger("refocus.storage")


class Storage:
    def __init__(self, db: Database, paths: Paths, clock: Clock) -> None:
        self.db = db
        self.paths = paths
        self.clock = clock
        self._view: dict | None = None
        self._view_at_ms = -10**12
        # Test hooks (FR-36 fault injection): override measured values.
        self.free_bytes_override: int | None = None
        self.used_bytes_override: int | None = None

    # ------------------------------------------------------------------ quota
    def used_bytes(self) -> int:
        if self.used_bytes_override is not None:
            return self.used_bytes_override
        total = 0
        for root, _dirs, files in os.walk(self.paths.data_dir):
            if Path(root) == self.paths.logs:
                continue
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                except OSError:
                    pass
        return total

    def free_bytes(self) -> int:
        if self.free_bytes_override is not None:
            return self.free_bytes_override
        try:
            return shutil.disk_usage(self.paths.data_dir).free
        except OSError:
            return 0

    def check_write(self, extra_bytes: int = 0) -> str | None:
        """None when a new file may be written, else 'low_disk' | 'quota'."""
        if self.free_bytes() - extra_bytes < config.MIN_FREE_BYTES:
            return "low_disk"
        if self.used_bytes() + extra_bytes > config.QUOTA_BYTES:
            return "quota"
        return None

    def view(self, now_ms: int, force: bool = False) -> dict:
        if force or self._view is None or now_ms - self._view_at_ms >= 10_000:
            reason = self.check_write(0)
            self._view = {
                "used_bytes": self.used_bytes(),
                "quota_bytes": config.QUOTA_BYTES,
                "free_bytes": self.free_bytes(),
                "blocked": reason is not None,
                "reason": reason,
            }
            self._view_at_ms = now_ms
        return self._view

    # ------------------------------------------------------------------ files
    def _remove_file(self, name: str) -> bool:
        """True when the file is gone. A locked file is queued for a later retry."""
        path = self.paths.clips / name
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError:
            self.db.execute(
                "INSERT OR IGNORE INTO pending_delete(path, since_utc) VALUES (?, ?)",
                (name, iso(self.clock.utc_now())),
            )
            return False
        if path.exists():
            self.db.execute(
                "INSERT OR IGNORE INTO pending_delete(path, since_utc) VALUES (?, ?)",
                (name, iso(self.clock.utc_now())),
            )
            return False
        self.db.execute("DELETE FROM pending_delete WHERE path = ?", (name,))
        return True

    def retry_pending_deletes(self) -> int:
        remaining = 0
        for row in self.db.all("SELECT path FROM pending_delete"):
            if not self._remove_file(row["path"]):
                remaining += 1
        return remaining

    def pending_count(self) -> int:
        return int(self.db.scalar("SELECT COUNT(*) FROM pending_delete") or 0)

    # ------------------------------------------------------------------ deletion
    def delete_events(self, eids: list[str], jobs=None) -> int:
        """Returns the number of files still waiting to be removed."""
        if not eids:
            return self.pending_count()
        marks = ",".join("?" for _ in eids)
        with self.db.tx():
            self.db.execute(f"UPDATE event SET deleting = 1 WHERE eid IN ({marks})", tuple(eids))
        if jobs is not None:
            jobs.forget([r["jid"] for r in self.db.all(f"SELECT jid FROM job WHERE eid IN ({marks})", tuple(eids))])
        names = [r["path"] for r in self.db.all(f"SELECT path FROM clip WHERE eid IN ({marks})", tuple(eids))]
        with self.db.tx():
            for name in names:
                self._remove_file(name)
            self.db.execute(f"DELETE FROM observation WHERE eid IN ({marks})", tuple(eids))
            self.db.execute(f"DELETE FROM command WHERE eid IN ({marks})", tuple(eids))
            self.db.execute(f"DELETE FROM event WHERE eid IN ({marks})", tuple(eids))
        self._view = None
        return self.pending_count()

    def purge_materials(self, eids: list[str], jobs=None) -> int:
        """Single-item delete: remove the recording, transcript, note and job of each event.
        The history record (detection time, alert history) stays until the session is deleted.
        Returns the number of files still waiting to be removed."""
        if not eids:
            return self.pending_count()
        marks = ",".join("?" for _ in eids)
        with self.db.tx():
            # While set, access is refused (410) and late worker results are dropped.
            self.db.execute(f"UPDATE event SET deleting = 1 WHERE eid IN ({marks})", tuple(eids))
        if jobs is not None:
            jobs.forget([r["jid"] for r in self.db.all(f"SELECT jid FROM job WHERE eid IN ({marks})", tuple(eids))])
        names = [r["path"] for r in self.db.all(f"SELECT path FROM clip WHERE eid IN ({marks})", tuple(eids))]
        with self.db.tx():
            for name in names:
                self._remove_file(name)
            self.db.execute(f"DELETE FROM note WHERE eid IN ({marks})", tuple(eids))
            self.db.execute(f"DELETE FROM job WHERE eid IN ({marks})", tuple(eids))
            self.db.execute(f"DELETE FROM clip WHERE eid IN ({marks})", tuple(eids))
            self.db.execute(
                f"UPDATE event SET deleting = 0, purged = 1, title = NULL, seen = 1 WHERE eid IN ({marks})", tuple(eids)
            )
        self._view = None
        return self.pending_count()

    def delete_session(self, sid: str, jobs=None) -> int:
        eids = [r["eid"] for r in self.db.all("SELECT eid FROM event WHERE sid = ?", (sid,))]
        pending = self.delete_events(eids, jobs)
        self.db.execute("DELETE FROM session WHERE sid = ?", (sid,))
        return pending

    def delete_all(self, jobs=None) -> int:
        eids = [r["eid"] for r in self.db.all("SELECT eid FROM event")]
        self.delete_events(eids, jobs)
        with self.db.tx():
            self.db.execute("DELETE FROM session")
            self.db.execute("DELETE FROM observation")
            self.db.execute("DELETE FROM mobile_test")
            self.db.execute("DELETE FROM command")
        self._sweep_orphans()
        self.db.checkpoint()
        return self.pending_count()

    # ------------------------------------------------------------------ retention
    def expire(self, retention_days: int, jobs=None) -> int:
        """Remove recordings / transcripts / notes older than the retention period.
        Session and event history (times, counts) is kept until the user deletes it."""
        cutoff = self.clock.utc_now() - timedelta(days=retention_days)
        expired: list[str] = []
        for row in self.db.all(
            "SELECT c.eid, c.path, c.created_utc FROM clip c JOIN event e ON e.eid = c.eid WHERE e.deleting = 0"
        ):
            if parse_iso(row["created_utc"]) < cutoff:
                expired.append(row["eid"])
        if not expired:
            return 0
        self.purge_materials(expired, jobs)
        log.info("retention removed content of %d event(s)", len(expired))
        return len(expired)

    # ------------------------------------------------------------------ recovery
    def _sweep_orphans(self) -> None:
        known = {r["path"] for r in self.db.all("SELECT path FROM clip")}
        known |= {r["path"] for r in self.db.all("SELECT path FROM pending_delete")}
        try:
            entries = list(self.paths.clips.iterdir())
        except OSError:
            return
        for entry in entries:
            if not entry.is_file():
                continue
            # Unfinished temp files and files that never got a DB row are not finished data.
            if entry.name.endswith(".tmp") or entry.name not in known:
                try:
                    entry.unlink()
                except OSError:
                    pass

    def recover(self) -> bool:
        """Startup integrity pass. Returns True when an unclean shutdown was found."""
        crashed = False
        now_iso = iso(self.clock.utc_now())
        with self.db.tx():
            for s in self.db.all("SELECT * FROM session WHERE status = 'active'"):
                crashed = True
                last = int(s["last_alive_ms"])
                self.db.execute(
                    "UPDATE interval SET end_ms = MAX(begin_ms, ?) WHERE sid = ? AND end_ms IS NULL", (last, s["sid"])
                )
                # An open event had no sealed recording: marked incomplete, never "completed".
                self.db.execute(
                    "UPDATE event SET closed_ms = MAX(detected_ms, ?), reaction = 'interrupted', incomplete = 1"
                    " WHERE sid = ? AND closed_ms IS NULL",
                    (last, s["sid"]),
                )
                end_utc = iso(parse_iso(s["start_utc"]) + timedelta(milliseconds=last))
                self.db.execute(
                    "UPDATE session SET status = 'interrupted', end_utc = ? WHERE sid = ?", (end_utc, s["sid"])
                )
        # Deletions that were interrupted finish now.
        leftover = [r["eid"] for r in self.db.all("SELECT eid FROM event WHERE deleting = 1")]
        if leftover:
            self.purge_materials(leftover)
        self.retry_pending_deletes()
        self._sweep_orphans()
        # Verify sealed files that still have work to do.
        for row in self.db.all(
            "SELECT c.cid, c.eid, c.path, c.sha256, j.jid FROM clip c JOIN job j ON j.eid = c.eid"
            " WHERE j.phase IN ('PENDING','TRANSCRIBING','SUMMARIZING')"
        ):
            path = self.paths.clips / row["path"]
            ok = path.is_file() and file_sha256(path) == row["sha256"]
            if not ok:
                self.db.execute(
                    "UPDATE job SET phase = 'FAILED', failed_stage = 'PENDING', error_code = 'clip_corrupt',"
                    " updated_utc = ? WHERE jid = ?",
                    (now_iso, row["jid"]),
                )
                self.db.execute("UPDATE event SET incomplete = 1 WHERE eid = ?", (row["eid"],))
        return crashed
