"""Local data lifecycle (FR-31, FR-33, FR-35): quota, retention, deletion, crash recovery.

Since DECISION DEC-048 the recording, its transcript and its note belong to a session.

- Before a recording starts and while it runs: free space >= 500 MB and user data <= 2 GB,
  otherwise audio is not kept (detection continues) — nothing recent is evicted to make room.
- Retention 1 / 7 / 30 days removes expired recordings, transcripts and notes only.
- Deletion: mark -> cancel jobs -> remove files -> verify -> clean DB. A locked file stays
  queued and is retried; nothing goes through the recycle bin. Deleting a note removes the
  session's recording, transcript and note; the history record goes with its session.
- After an unclean stop the recording that was being written is sealed from what reached
  the disk and marked partial.
Called under the orchestrator lock.
"""

from __future__ import annotations

import logging
import os
import shutil
from datetime import timedelta
from pathlib import Path

from . import config
from .clock import Clock, iso, parse_iso
from .config import Paths
from .db import Database
from .recording import HEADER_BYTES, PART_SUFFIX, file_sha256, seal_part

log = logging.getLogger("refocus.storage")


class Storage:
    def __init__(self, db: Database, paths: Paths, clock: Clock) -> None:
        self.db = db
        self.paths = paths
        self.clock = clock
        self._view: dict | None = None
        self._view_at_ms = -10**12
        # Sessions whose recording was sealed by recover(): the caller queues their jobs.
        self.recovered: list[str] = []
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
        """None when recording may start or go on, else 'low_disk' | 'quota'."""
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

    def _recording_files(self, sids: list[str]) -> list[str]:
        """File names a session's recording may be under: sealed, and still being written."""
        if not sids:
            return []
        marks = ",".join("?" for _ in sids)
        names: list[str] = []
        for row in self.db.all(f"SELECT path FROM clip WHERE sid IN ({marks})", tuple(sids)):
            names += [row["path"], row["path"] + PART_SUFFIX]
        return names

    # ------------------------------------------------------------------ deletion
    def purge_materials(self, sids: list[str], jobs=None) -> int:
        """Delete a note: remove the recording, transcript, note and job of each session.
        The history record (times, events, alert history) stays until the session is deleted.
        Returns the number of files still waiting to be removed."""
        if not sids:
            return self.pending_count()
        marks = ",".join("?" for _ in sids)
        with self.db.tx():
            # While set, access is refused (410) and late worker results are dropped.
            self.db.execute(f"UPDATE session SET deleting = 1 WHERE sid IN ({marks})", tuple(sids))
        if jobs is not None:
            jobs.forget([r["jid"] for r in self.db.all(f"SELECT jid FROM job WHERE sid IN ({marks})", tuple(sids))])
        names = self._recording_files(sids)
        with self.db.tx():
            for name in names:
                self._remove_file(name)
            self.db.execute(f"DELETE FROM note WHERE sid IN ({marks})", tuple(sids))
            self.db.execute(f"DELETE FROM job WHERE sid IN ({marks})", tuple(sids))
            self.db.execute(f"DELETE FROM clip WHERE sid IN ({marks})", tuple(sids))  # segments cascade
            self.db.execute(
                f"UPDATE session SET deleting = 0, purged = 1, title = NULL, seen = 1 WHERE sid IN ({marks})",
                tuple(sids),
            )
        self._view = None
        return self.pending_count()

    def delete_session(self, sid: str, jobs=None) -> int:
        """The session and everything of it: recording, transcript, note and history."""
        self.purge_materials([sid], jobs)
        with self.db.tx():
            eids = [r["eid"] for r in self.db.all("SELECT eid FROM event WHERE sid = ?", (sid,))]
            if eids:
                marks = ",".join("?" for _ in eids)
                self.db.execute(f"DELETE FROM observation WHERE eid IN ({marks})", tuple(eids))
                self.db.execute(f"DELETE FROM command WHERE eid IN ({marks})", tuple(eids))
            self.db.execute("DELETE FROM session WHERE sid = ?", (sid,))  # events, intervals, consent cascade
        self._view = None
        return self.pending_count()

    def delete_all(self, jobs=None) -> int:
        sids = [r["sid"] for r in self.db.all("SELECT sid FROM session")]
        self.purge_materials(sids, jobs)
        with self.db.tx():
            self.db.execute("DELETE FROM session")
            self.db.execute("DELETE FROM observation")
            self.db.execute("DELETE FROM mobile_test")
            self.db.execute("DELETE FROM command")
        self.purge_legacy()
        self._sweep_orphans()
        self.db.checkpoint()
        return self.pending_count()

    # ------------------------------------------------------------------ retention
    def expire(self, retention_days: int, jobs=None) -> int:
        """Remove recordings / transcripts / notes older than the retention period.
        Session and event history (times, counts) is kept until the user deletes it."""
        cutoff = self.clock.utc_now() - timedelta(days=retention_days)
        expired = [
            row["sid"]
            for row in self.db.all(
                "SELECT c.sid, c.created_utc FROM clip c JOIN session s ON s.sid = c.sid"
                " WHERE c.sealed = 1 AND s.deleting = 0"
            )
            if parse_iso(row["created_utc"]) < cutoff
        ]
        if not expired:
            return 0
        self.purge_materials(expired, jobs)
        log.info("retention removed the recording and note of %d session(s)", len(expired))
        return len(expired)

    # ------------------------------------------------------------------ schema 1 leftovers
    def purge_legacy(self) -> int:
        """Remove what a schema-1 database kept per drowsiness event: the clips, and then the
        tables set aside by the DB layer (DEC-048). There is no place for them in schema 2,
        and data that no screen shows must not stay on the disk. History rows are untouched.
        Returns the number of clips removed."""
        tables = self.db.legacy_tables()
        if not tables:
            return 0
        names: list[str] = []
        if "legacy_v1_clip" in tables:
            names = [r["path"] for r in self.db.all("SELECT path FROM legacy_v1_clip")]
        with self.db.tx():
            for name in names:
                self._remove_file(name)
            # Children first: legacy_v1_segment refers to legacy_v1_clip.
            for table in ("legacy_v1_note", "legacy_v1_job", "legacy_v1_segment", "legacy_v1_clip"):
                if table in tables:
                    self.db.execute(f"DROP TABLE {table}")
        self._view = None
        log.info("schema 1 -> 2: removed %d event clip(s) with their transcripts and notes", len(names))
        return len(names)

    # ------------------------------------------------------------------ recovery
    def _sweep_orphans(self) -> None:
        known = {r["path"] for r in self.db.all("SELECT path FROM clip WHERE sealed = 1")}
        known |= {r["path"] + PART_SUFFIX for r in self.db.all("SELECT path FROM clip WHERE sealed = 0")}
        known |= {r["path"] for r in self.db.all("SELECT path FROM pending_delete")}
        try:
            entries = list(self.paths.clips.iterdir())
        except OSError:
            return
        for entry in entries:
            if not entry.is_file():
                continue
            # Files that never got a DB row, or whose row is gone, are not finished data.
            if entry.name not in known:
                try:
                    entry.unlink()
                except OSError:
                    pass

    def _seal_interrupted(self) -> None:
        """A recording whose sealing was never recorded: seal what reached the disk, or drop
        the row when nothing did.

        Two ways to get here. The backend died while the session ran: the `.part` is sealed
        and marked partial. Or the session was stopped and the backend went away while the
        file was being sealed (quit during the hash of a long lecture): the recording is
        whole, whether the rename had already happened or not, and is not marked partial."""
        self.recovered = []
        for row in self.db.all(
            "SELECT c.*, s.status FROM clip c JOIN session s ON s.sid = c.sid WHERE c.sealed = 0"
        ):
            part = self.paths.clips / (row["path"] + PART_SUFFIX)
            final = self.paths.clips / row["path"]
            try:
                if part.is_file() and os.path.getsize(part) > HEADER_BYTES + 1:
                    sha, size, samples = seal_part(part, final)
                elif not part.exists() and final.is_file() and os.path.getsize(final) > HEADER_BYTES + 1:
                    # Renamed already; only the row was left behind.
                    size = os.path.getsize(final)
                    sha, samples = file_sha256(final), (size - HEADER_BYTES) // 2
                else:
                    part.unlink(missing_ok=True)
                    self.db.execute("DELETE FROM clip WHERE cid = ?", (row["cid"],))
                    continue
            except OSError as exc:
                log.error("interrupted recording could not be sealed: %s", type(exc).__name__)
                continue
            # After a crash the last checkpoint may be a few seconds behind the file: gaps after
            # it are unknown, which is what `partial` tells the reader. A session that was
            # stopped wrote its final position and gaps before the sealing began.
            partial = 0 if row["status"] == "stopped" else 1
            self.db.execute(
                "UPDATE clip SET sealed = 1, partial = ?, sha256 = ?, bytes = ?, samples = ? WHERE cid = ?",
                (partial, sha, size, samples, row["cid"]),
            )
            self.recovered.append(row["sid"])
            log.info(
                "sealed %s recording (%d s)", "an interrupted" if partial else "a stopped", samples // config.SAMPLE_RATE
            )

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
                # An open event has no confirmed end: marked incomplete, never "completed".
                self.db.execute(
                    "UPDATE event SET closed_ms = MAX(detected_ms, ?), reaction = 'interrupted', incomplete = 1"
                    " WHERE sid = ? AND closed_ms IS NULL",
                    (last, s["sid"]),
                )
                end_utc = iso(parse_iso(s["start_utc"]) + timedelta(milliseconds=last))
                self.db.execute(
                    "UPDATE session SET status = 'interrupted', end_utc = ? WHERE sid = ?", (end_utc, s["sid"])
                )
        self.purge_legacy()
        # Deletions that were interrupted finish now.
        leftover = [r["sid"] for r in self.db.all("SELECT sid FROM session WHERE deleting = 1")]
        if leftover:
            self.purge_materials(leftover)
        self._seal_interrupted()
        self.retry_pending_deletes()
        self._sweep_orphans()
        # Verify sealed files that still have work to do.
        for row in self.db.all(
            "SELECT c.cid, c.sid, c.path, c.sha256, j.jid FROM clip c JOIN job j ON j.sid = c.sid"
            " WHERE c.sealed = 1 AND j.phase IN ('PENDING','TRANSCRIBING','SUMMARIZING')"
        ):
            path = self.paths.clips / row["path"]
            ok = path.is_file() and file_sha256(path) == row["sha256"]
            if not ok:
                self.db.execute(
                    "UPDATE job SET phase = 'FAILED', failed_stage = 'PENDING', error_code = 'clip_corrupt',"
                    " updated_utc = ? WHERE jid = ?",
                    (now_iso, row["jid"]),
                )
        return crashed
