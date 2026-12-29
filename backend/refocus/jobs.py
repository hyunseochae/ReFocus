"""Recovery job state machine (FR-25, FR-26, FR-27, FR-28, FR-34).

One job per session (DECISION DEC-048): when a recorded session stops, its whole recording
is transcribed once and, with consent, summarised once.

PENDING -> TRANSCRIBING -> SUMMARIZING -> COMPLETED, or FAILED with the stage to resume.
- A finished transcript is a checkpoint: a summary retry never transcribes again.
- Consent and budget are checked immediately before every send.
- 429 / 5xx: Retry-After or 5 s then 30 s, at most 2 automatic retries.
- 401 / malformed answers / a lost response are never retried automatically.
- Results for a session scheduled for deletion are discarded, never committed.
Called only under the orchestrator lock (single state writer).
"""

from __future__ import annotations

import logging
import sqlite3
import uuid
from datetime import timedelta
from typing import Any, Callable

from . import config
from .clock import Clock, iso
from .config import Paths
from .db import Database
from .errors import ApiError
from .summary import EvidenceError, SummaryOutcome, cost_usd, estimate_request_usd, verify_note

log = logging.getLogger("refocus.jobs")

ACTIVE_PHASES = ("PENDING", "TRANSCRIBING", "SUMMARIZING")


def job_view(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    return {
        "jid": row["jid"],
        "sid": row["sid"],
        "phase": row["phase"],
        "failed_stage": row["failed_stage"],
        "attempt": row["attempt"],
        "revision": row["revision"],
        "error_code": row["error_code"],
        "retry_at_utc": row["retry_at_utc"],
        "variant": row["variant"],
        "updated_utc": row["updated_utc"],
    }


class JobManager:
    def __init__(
        self,
        db: Database,
        clock: Clock,
        paths: Paths,
        executor: Any,
        secrets: Any,
        *,
        stub_flags: Callable[[], dict] = lambda: {},
        on_change: Callable[[], None] = lambda: None,
    ) -> None:
        self.db = db
        self.clock = clock
        self.paths = paths
        self.executor = executor
        self.secrets = secrets
        self.stub_flags = stub_flags
        self.on_change = on_change
        self._running: str | None = None
        self._retry_due: dict[str, int] = {}
        self._idle_since: int | None = None
        self.overflow_notice = False

    # ------------------------------------------------------------------ queue
    def enqueue(self, sid: str) -> str:
        """Idempotent on (sid, revision). More than 3 waiting -> kept for a manual retry."""
        now = iso(self.clock.utc_now())
        with self.db.tx():
            existing = self.db.one("SELECT jid FROM job WHERE sid = ? AND revision = 1", (sid,))
            if existing:
                return existing["jid"]
            waiting = self.db.scalar("SELECT COUNT(*) FROM job WHERE phase = 'PENDING'")
            jid = uuid.uuid4().hex
            if waiting >= config.MAX_PENDING_JOBS:
                self.db.execute(
                    "INSERT INTO job(jid, sid, phase, failed_stage, error_code, created_utc, updated_utc)"
                    " VALUES (?, ?, 'FAILED', 'PENDING', 'queue_overflow', ?, ?)",
                    (jid, sid, now, now),
                )
                self.overflow_notice = True
            else:
                self.db.execute(
                    "INSERT INTO job(jid, sid, phase, created_utc, updated_utc) VALUES (?, ?, 'PENDING', ?, ?)",
                    (jid, sid, now, now),
                )
        self.on_change()
        return jid

    def tick(self, now_ms: int) -> None:
        for result in self.executor.poll():
            self._on_result(result, now_ms)
        if self._running is None and not self.executor.busy:
            for jid, due in sorted(self._retry_due.items(), key=lambda kv: kv[1]):
                if now_ms >= due:
                    del self._retry_due[jid]
                    row = self._job(jid)
                    if row is not None and row["phase"] == "SUMMARIZING":
                        self._start_summary(row, now_ms)
                    break
        self._dispatch(now_ms)
        if self._running is None and not self.executor.busy:
            if self._idle_since is None:
                self._idle_since = now_ms
            elif now_ms - self._idle_since > 5 * 60_000 and not self._retry_due:
                self.executor.stop_if_idle()
        else:
            self._idle_since = None

    def _dispatch(self, now_ms: int) -> None:
        if self._running is not None or self.executor.busy:
            return
        row = self.db.one(
            "SELECT j.* FROM job j JOIN session s ON s.sid = j.sid"
            " WHERE j.phase = 'PENDING' AND s.deleting = 0 ORDER BY j.created_utc, j.rowid LIMIT 1"
        )
        if row is None:
            return
        jid = row["jid"]
        clip = self.db.one("SELECT * FROM clip WHERE sid = ? AND sealed = 1", (row["sid"],))
        if clip is None or not (self.paths.clips / clip["path"]).is_file():
            self._fail(jid, "PENDING", "clip_missing")
            return
        self._set(jid, attempt=row["attempt"] + 1, error_code=None, failed_stage=None, variant=None)
        if row["transcribed"]:
            self._start_summary(self._job(jid), now_ms)
            return
        self._set(jid, phase="TRANSCRIBING")
        flags = self.stub_flags()
        self.executor.submit(
            {
                "op": "transcribe",
                "jid": jid,
                "wav": str(self.paths.clips / clip["path"]),
                "stub_stt": bool(flags.get("stt")),
            }
        )
        self._running = jid
        self.on_change()

    # ------------------------------------------------------------------ results
    def _on_result(self, result: dict, now_ms: int) -> None:
        jid = result.get("jid")
        if self._running == jid:
            self._running = None
        row = self._job(jid) if jid else None
        if row is None:
            return  # deleted meanwhile: a late result is never committed (FR-31)
        session = self.db.one("SELECT deleting FROM session WHERE sid = ?", (row["sid"],))
        if session is None or session["deleting"]:
            return
        op = result.get("op")
        if op == "transcribe" and row["phase"] == "TRANSCRIBING":
            self._on_transcribed(row, result, now_ms)
        elif op == "summarize" and row["phase"] == "SUMMARIZING":
            self._on_summarized(row, result, now_ms)

    def _on_transcribed(self, row: sqlite3.Row, result: dict, now_ms: int) -> None:
        jid = row["jid"]
        if not result.get("ok"):
            code = "stt_model_missing" if result.get("error") == "stt_model_missing" else "stt_failed"
            self._fail(jid, "TRANSCRIBING", code)
            return
        clip = self.db.one("SELECT * FROM clip WHERE sid = ?", (row["sid"],))
        if clip is None:
            self._fail(jid, "TRANSCRIBING", "clip_missing")
            return
        duration_ms = clip["samples"] * 1000 // config.SAMPLE_RATE
        segments = []
        for seg in sorted(result.get("segments") or [], key=lambda s: (s["t0"], s["t1"])):
            t0 = max(0, min(int(seg["t0"]), duration_ms))
            t1 = max(0, min(int(seg["t1"]), duration_ms))
            text = str(seg.get("text") or "").strip()
            if t1 <= t0 or not text:
                continue
            segments.append((t0, t1, text, "uncertain" if seg.get("flag") == "uncertain" else "ok"))
        with self.db.tx():
            self.db.execute("DELETE FROM segment WHERE cid = ?", (clip["cid"],))
            for i, (t0, t1, text, flag) in enumerate(segments, start=1):
                self.db.execute(
                    "INSERT INTO segment(seg_id, cid, t0, t1, text, flag) VALUES (?, ?, ?, ?, ?, ?)",
                    (f"{clip['cid'][:8]}-{i:04d}", clip["cid"], t0, t1, text, flag),
                )
            self._set(jid, transcribed=1)
        if not segments:
            # Silence: "no content", and no summary request is ever made (FR-26).
            self._complete(jid, "no_speech")
            return
        self._start_summary(self._job(jid), now_ms)

    def _start_summary(self, row: sqlite3.Row | None, now_ms: int) -> None:
        if row is None:
            return
        jid = row["jid"]
        session = self.db.one("SELECT deleting FROM session WHERE sid = ?", (row["sid"],))
        if session is None or session["deleting"]:
            return
        # Checked right before sending, every time (FR-27, FR-34).
        if not self.external_summary_allowed(row["sid"]):
            self._complete(jid, "transcript_only")
            return
        flags = self.stub_flags()
        stub_api = bool(flags.get("api"))
        key = None
        if not stub_api:
            key = self.secrets.get("openai_api_key")
            if not key:
                self._fail(jid, "SUMMARIZING", "summary_auth")
                return
        # Only ids, text and the "uncertain" flag are sent. Where in the lecture the user
        # dozed stays on this PC: the marks in the note are worked out locally (DEC-048).
        segments = [
            {"id": s["seg_id"], "text": s["text"], "uncertain": s["flag"] == "uncertain"}
            for s in self.db.all(
                "SELECT s.* FROM segment s JOIN clip c ON c.cid = s.cid WHERE c.sid = ? ORDER BY s.t0, s.t1",
                (row["sid"],),
            )
        ]
        if not segments:
            self._complete(jid, "no_speech")
            return
        if not stub_api and not self.within_budget(estimate_request_usd(segments)):
            self._fail(jid, "SUMMARIZING", "summary_budget")
            return
        self._set(jid, phase="SUMMARIZING", retry_at_utc=None, failed_stage=None)
        self.executor.submit(
            {
                "op": "summarize",
                "jid": jid,
                "model": self.db.get_setting("summary_model", config.DEFAULT_SUMMARY_MODEL),
                "api_key": key,
                "segments": segments,
                "stub_api": stub_api,
            }
        )
        self._running = jid
        self.on_change()

    def _on_summarized(self, row: sqlite3.Row, result: dict, now_ms: int) -> None:
        jid = row["jid"]
        if not result.get("ok"):
            # The worker died mid-request: the answer may have been billed.
            self._fail(jid, "SUMMARIZING", "summary_response_lost")
            return
        outcome = SummaryOutcome.from_dict(result["outcome"])
        self._record_usage(outcome)
        kind = outcome.kind
        if kind == "ok":
            valid = {
                r["seg_id"]
                for r in self.db.all(
                    "SELECT s.seg_id FROM segment s JOIN clip c ON c.cid = s.cid WHERE c.sid = ?", (row["sid"],)
                )
            }
            try:
                verified = verify_note(outcome.note or {}, valid)
            except EvidenceError:
                self._fail(jid, "SUMMARIZING", "summary_evidence")
                return
            import json

            with self.db.tx():
                self.db.execute(
                    "INSERT INTO note(sid, json, model, hidden_count, created_utc) VALUES (?, ?, ?, ?, ?)"
                    " ON CONFLICT(sid) DO UPDATE SET json = excluded.json, model = excluded.model,"
                    " hidden_count = excluded.hidden_count, created_utc = excluded.created_utc",
                    (
                        row["sid"],
                        json.dumps(verified.body, ensure_ascii=False),
                        outcome.model,
                        verified.hidden_count,
                        iso(self.clock.utc_now()),
                    ),
                )
                if verified.title:
                    self.db.execute("UPDATE session SET title = ? WHERE sid = ?", (verified.title, row["sid"]))
                self._complete(jid, "full")
        elif kind == "refused":
            self._complete(jid, "transcript_only")
        elif kind in ("retryable", "network"):
            code = (
                "summary_network"
                if kind == "network"
                else ("summary_rate_limited" if outcome.status == 429 else "summary_server")
            )
            done = row["auto_retries"]
            if done < config.MAX_AUTO_RETRIES:
                delay_s = outcome.retry_after_s if outcome.retry_after_s is not None else config.RETRY_DELAYS_S[done]
                self._retry_due[jid] = now_ms + int(delay_s * 1000)
                self._set(
                    jid,
                    auto_retries=done + 1,
                    error_code=code,
                    retry_at_utc=iso(self.clock.utc_now() + timedelta(seconds=delay_s)),
                )
                self.on_change()
            else:
                self._fail(jid, "SUMMARIZING", code)
        elif kind == "auth":
            self._fail(jid, "SUMMARIZING", "summary_auth")
        elif kind == "response_lost":
            self._fail(jid, "SUMMARIZING", "summary_response_lost")
        else:
            self._fail(jid, "SUMMARIZING", "summary_format")

    # ------------------------------------------------------------------ commands
    def retry(self, jid: str) -> dict:
        row = self._job(jid)
        if row is None:
            raise ApiError(404, "not_found")
        session = self.db.one("SELECT deleting FROM session WHERE sid = ?", (row["sid"],))
        if session is None or session["deleting"]:
            raise ApiError(410, "deletion_scheduled")
        if row["phase"] in ACTIVE_PHASES:
            raise ApiError(409, "job_in_progress")
        if row["phase"] == "COMPLETED" and row["variant"] != "transcript_only":
            raise ApiError(409, "invalid_state")
        self._retry_due.pop(jid, None)
        self._set(jid, phase="PENDING", error_code=None, failed_stage=None, auto_retries=0, retry_at_utc=None)
        self.on_change()
        return job_view(self._job(jid))  # type: ignore[return-value]

    def forget(self, jids: list[str]) -> None:
        """Deletion: stop tracking. A result that is still in flight is dropped on arrival."""
        for jid in jids:
            self._retry_due.pop(jid, None)

    def recover_on_start(self) -> None:
        """After a restart nothing is in flight: resume from checkpoints (FR-35)."""
        now = iso(self.clock.utc_now())
        with self.db.tx():
            self.db.execute(
                "UPDATE job SET phase = 'PENDING', updated_utc = ? WHERE phase = 'TRANSCRIBING'", (now,)
            )
            # A summary request may have been sent before the stop: never re-sent automatically.
            self.db.execute(
                "UPDATE job SET phase = 'FAILED', failed_stage = 'SUMMARIZING', error_code = 'interrupted',"
                " retry_at_utc = NULL, updated_utc = ? WHERE phase = 'SUMMARIZING'",
                (now,),
            )

    def shutdown(self) -> None:
        self.executor.shutdown()

    # ------------------------------------------------------------------ queries
    def external_summary_allowed(self, sid: str) -> bool:
        row = self.db.one(
            "SELECT revoked_at FROM consent WHERE sid = ? AND permission = 'external_summary' ORDER BY id DESC LIMIT 1",
            (sid,),
        )
        return row is not None and row["revoked_at"] is None

    def month_key(self) -> str:
        return self.clock.utc_now().strftime("%Y-%m")

    def month_cost(self) -> float:
        return float(self.db.scalar("SELECT cost_usd FROM usage WHERE month = ?", (self.month_key(),)) or 0.0)

    def within_budget(self, request_usd: float = config.ESTIMATED_REQUEST_USD) -> bool:
        budget = float(self.db.get_setting("monthly_budget_usd", config.DEFAULT_MONTHLY_BUDGET_USD))
        return self.month_cost() + request_usd <= budget

    def views(self) -> list[dict]:
        rows = self.db.all(
            "SELECT j.* FROM job j JOIN session s ON s.sid = j.sid WHERE s.deleting = 0"
            " AND j.phase IN ('PENDING','TRANSCRIBING','SUMMARIZING','FAILED') ORDER BY j.created_utc, j.rowid"
        )
        return [job_view(r) for r in rows]  # type: ignore[misc]

    def view_for_session(self, sid: str) -> dict | None:
        return job_view(self.db.one("SELECT * FROM job WHERE sid = ? ORDER BY revision DESC LIMIT 1", (sid,)))

    @property
    def running_jid(self) -> str | None:
        return self._running

    # ------------------------------------------------------------------ helpers
    def _job(self, jid: str) -> sqlite3.Row | None:
        return self.db.one("SELECT * FROM job WHERE jid = ?", (jid,))

    def _set(self, jid: str, **fields: Any) -> None:
        fields["updated_utc"] = iso(self.clock.utc_now())
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(f"UPDATE job SET {cols} WHERE jid = ?", (*fields.values(), jid))

    def _complete(self, jid: str, variant: str) -> None:
        self._retry_due.pop(jid, None)
        self._set(jid, phase="COMPLETED", variant=variant, error_code=None, failed_stage=None, retry_at_utc=None)
        self.on_change()

    def _fail(self, jid: str, stage: str, code: str) -> None:
        self._retry_due.pop(jid, None)
        self._set(jid, phase="FAILED", failed_stage=stage, error_code=code, retry_at_utc=None)
        log.warning("job %s failed at %s: %s", jid[:8], stage, code)
        self.on_change()

    def _record_usage(self, outcome: SummaryOutcome) -> None:
        if not (outcome.input_tokens or outcome.output_tokens):
            return
        self.db.execute(
            "INSERT INTO usage(month, requests, input_tokens, output_tokens, cost_usd) VALUES (?, 1, ?, ?, ?)"
            " ON CONFLICT(month) DO UPDATE SET requests = requests + 1,"
            " input_tokens = input_tokens + excluded.input_tokens,"
            " output_tokens = output_tokens + excluded.output_tokens, cost_usd = cost_usd + excluded.cost_usd",
            (
                self.month_key(),
                outcome.input_tokens,
                outcome.output_tokens,
                cost_usd(outcome.input_tokens, outcome.output_tokens),
            ),
        )
