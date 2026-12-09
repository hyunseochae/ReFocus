"""Read models for notes and history (FR-28, FR-29, FR-30), shaped like app/src/shared/contract.ts.

Times shown to the user are derived from the session's start UTC plus monotonic offsets.
Awake time is NULL when no reaction was confirmed — it is never reported as 0, and event
counts are never turned into a concentration or achievement score.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import timedelta

from . import config
from .clock import iso, parse_iso
from .db import Database
from .errors import ApiError
from .jobs import job_view

MEDIA_SCHEME = "refocus-media"


def _utc(start_utc: str, ms: int | None) -> str | None:
    if ms is None:
        return None
    return iso(parse_iso(start_utc) + timedelta(milliseconds=int(ms)))


def _latest_job(db: Database, eid: str) -> sqlite3.Row | None:
    return db.one("SELECT * FROM job WHERE eid = ? ORDER BY revision DESC LIMIT 1", (eid,))


def _status(job: sqlite3.Row | None) -> str:
    if job is None:
        return "partial"
    if job["phase"] == "COMPLETED":
        return "ready"
    if job["phase"] == "FAILED":
        return "failed"
    return "processing"


def _default_title(start_utc: str, detected_ms: int) -> str:
    local = (parse_iso(start_utc) + timedelta(milliseconds=detected_ms)).astimezone()
    return f"{local:%H:%M} 놓친 구간"


def _note_item(db: Database, row: sqlite3.Row) -> dict:
    job = _latest_job(db, row["eid"])
    return {
        "eid": row["eid"],
        "sid": row["sid"],
        "title": row["title"] or _default_title(row["start_utc"], row["detected_ms"]),
        "detected_utc": _utc(row["start_utc"], row["detected_ms"]),
        "duration_ms": row["samples"] * 1000 // config.SAMPLE_RATE,
        "status": _status(job),
        "variant": job["variant"] if job is not None else None,
        "seen": bool(row["seen"]),
        "job": job_view(job),
    }


_NOTE_SQL = (
    "SELECT e.*, s.start_utc, c.cid, c.samples, c.partial, c.start_ms AS clip_start_ms, c.gaps, c.detected_at_ms"
    " FROM event e JOIN session s ON s.sid = e.sid JOIN clip c ON c.eid = e.eid WHERE e.deleting = 0"
)


def notes_list(db: Database) -> list[dict]:
    rows = db.all(_NOTE_SQL)
    items = [_note_item(db, r) for r in rows]
    items.sort(key=lambda i: i["detected_utc"], reverse=True)  # newest first (FR-28)
    return items


def note_detail(db: Database, eid: str) -> dict:
    gone = db.one("SELECT deleting FROM event WHERE eid = ?", (eid,))
    if gone is None:
        raise ApiError(404, "not_found")
    if gone["deleting"]:
        raise ApiError(410, "deletion_scheduled")
    row = db.one(_NOTE_SQL + " AND e.eid = ?", (eid,))
    if row is None:
        raise ApiError(404, "not_found")
    item = _note_item(db, row)
    segments = [
        {"seg_id": s["seg_id"], "t0": s["t0"], "t1": s["t1"], "text": s["text"], "flag": s["flag"]}
        for s in db.all("SELECT * FROM segment WHERE cid = ? ORDER BY t0, t1", (row["cid"],))
    ]
    note = db.one("SELECT * FROM note WHERE eid = ?", (eid,))
    item.update(
        {
            "model": note["model"] if note else None,
            "clip": {
                "cid": row["cid"],
                "duration_ms": row["samples"] * 1000 // config.SAMPLE_RATE,
                "start_utc": _utc(row["start_utc"], row["clip_start_ms"]),
                "detected_at_ms": row["detected_at_ms"],
                "gaps": json.loads(row["gaps"]),
                "partial": bool(row["partial"]),
                # Opaque: the main process maps it to the authenticated local stream.
                "audio_url": f"{MEDIA_SCHEME}://clip/{row['cid']}",
            },
            "segments": segments,
            "note": json.loads(note["json"]) if note else None,
            "hidden_count": note["hidden_count"] if note else 0,
        }
    )
    return item


def _session_item(db: Database, s: sqlite3.Row, live: dict | None) -> dict:
    if live is not None and live.get("sid") == s["sid"]:
        active_ms = live["active_ms"]
    else:
        active_ms = int(
            db.scalar(
                "SELECT COALESCE(SUM(MAX(0, COALESCE(end_ms, begin_ms) - begin_ms)), 0) FROM interval WHERE sid = ?",
                (s["sid"],),
            )
        )
    return {
        "sid": s["sid"],
        "started_utc": s["start_utc"],
        "ended_utc": s["end_utc"],
        "status": s["status"],
        "active_ms": active_ms,
        "event_count": int(db.scalar("SELECT COUNT(*) FROM event WHERE sid = ? AND deleting = 0", (s["sid"],))),
        "recording": s["recording"],
    }


def history_list(db: Database, live: dict | None = None) -> list[dict]:
    rows = db.all("SELECT * FROM session ORDER BY start_utc DESC")
    return [_session_item(db, r, live) for r in rows]


def history_detail(db: Database, sid: str, live: dict | None = None) -> dict:
    s = db.one("SELECT * FROM session WHERE sid = ?", (sid,))
    if s is None:
        raise ApiError(404, "not_found")
    item = _session_item(db, s, live)
    now_rel = live["now_rel_ms"] if (live is not None and live.get("sid") == sid) else None
    intervals = []
    for iv in db.all("SELECT * FROM interval WHERE sid = ? ORDER BY begin_ms", (sid,)):
        end = iv["end_ms"]
        effective_end = end if end is not None else (now_rel if now_rel is not None else iv["begin_ms"])
        intervals.append(
            {
                "begin_utc": _utc(s["start_utc"], iv["begin_ms"]),
                "end_utc": _utc(s["start_utc"], end),
                "duration_ms": max(0, effective_end - iv["begin_ms"]),
            }
        )
    events = []
    for e in db.all("SELECT * FROM event WHERE sid = ? AND deleting = 0 ORDER BY detected_ms", (sid,)):
        clip = db.one("SELECT cid, samples, partial FROM clip WHERE eid = ?", (e["eid"],))
        job = _latest_job(db, e["eid"])
        confirmed = e["reaction"] in ("direct", "estimated") and e["closed_ms"] is not None
        events.append(
            {
                "eid": e["eid"],
                "detected_utc": _utc(s["start_utc"], e["detected_ms"]),
                "closed_utc": _utc(s["start_utc"], e["closed_ms"]),
                "reason": e["reason"],
                "reaction": e["reaction"],
                # NULL unless an awake confirmation exists (S13).
                "awake_ms": (e["closed_ms"] - e["detected_ms"]) if confirmed else None,
                "alerts": [
                    {
                        "stage": a["stage"],
                        "attempted_utc": _utc(s["start_utc"], a["attempted_ms"]),
                        "provider_status": a["provider_status"],
                    }
                    for a in db.all(
                        "SELECT * FROM alert WHERE eid = ? ORDER BY CASE stage WHEN 'mobile_1' THEN 0"
                        " WHEN 'mobile_2' THEN 1 ELSE 2 END",
                        (e["eid"],),
                    )
                ],
                "clip": (
                    {
                        "cid": clip["cid"],
                        "duration_ms": clip["samples"] * 1000 // config.SAMPLE_RATE,
                        "partial": bool(clip["partial"]),
                    }
                    if clip
                    else None
                ),
                "job": job_view(job),
                # "There is something to open": a finished job (summary, transcript only or no speech).
                "has_note": (job is not None and job["phase"] == "COMPLETED")
                or db.one("SELECT 1 FROM note WHERE eid = ?", (e["eid"],)) is not None,
                "incomplete": bool(e["incomplete"]),
                "observations": int(db.scalar("SELECT COUNT(*) FROM observation WHERE eid = ?", (e["eid"],))),
            }
        )
    item["intervals"] = intervals
    item["events"] = events
    return item
