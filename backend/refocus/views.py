"""Read models for notes and history (FR-28, FR-29, FR-30), shaped like app/src/shared/contract.ts.

Times shown to the user are derived from the session's start UTC plus monotonic offsets.
Awake time is NULL when no reaction was confirmed — it is never reported as 0, and event
counts are never turned into a concentration or achievement score.

A note is the note of one session (DECISION DEC-048): the transcript and the summary of the
whole recording, with the ranges the user dozed through marked on it. Those marks are
computed here, from the events of the session, and nowhere else.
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
from .recording import SAMPLES_PER_MS, Gap, Timeline

MEDIA_SCHEME = "refocus-media"


def _utc(start_utc: str, ms: int | None) -> str | None:
    if ms is None:
        return None
    return iso(parse_iso(start_utc) + timedelta(milliseconds=int(ms)))


def _latest_job(db: Database, sid: str) -> sqlite3.Row | None:
    return db.one("SELECT * FROM job WHERE sid = ? ORDER BY revision DESC LIMIT 1", (sid,))


def _status(job: sqlite3.Row | None) -> str:
    if job is None:
        return "partial"
    if job["phase"] == "COMPLETED":
        return "ready"
    if job["phase"] == "FAILED":
        return "failed"
    return "processing"


def _default_title(start_utc: str) -> str:
    local = parse_iso(start_utc).astimezone()
    return f"{local:%H:%M} 강의 노트"


def _timeline(row: sqlite3.Row) -> Timeline:
    """The recording's time <-> position map, rebuilt from its row. Times are session ms."""
    gaps = [Gap(int(g["at_ms"]) * SAMPLES_PER_MS, int(g["duration_ms"])) for g in json.loads(row["gaps"] or "[]")]
    return Timeline(int(row["clip_start_ms"]), int(row["samples"]), gaps)


def dozed_ranges(db: Database, row: sqlite3.Row) -> list[dict]:
    """Where in the recording the user dozed: one range per drowsiness event, from the start
    of the sign that was confirmed to the end of the event, as positions in the recording.

    An event the user answered with "false alarm" is not a dozed range. An event that fell
    wholly into time that was not recorded (a pause, a lost microphone, before the first
    sample) has no position and is left out; it is still in the session's history."""
    tl = _timeline(row)
    ranges: list[dict] = []
    for e in db.all("SELECT * FROM event WHERE sid = ? ORDER BY detected_ms", (row["sid"],)):
        if e["reaction"] == "false_alarm" or e["closed_ms"] is None:
            continue
        begin = e["onset_ms"] if e["onset_ms"] is not None else e["detected_ms"]
        t0, t1 = tl.audio_ms_at(int(begin)), tl.audio_ms_at(int(e["closed_ms"]))
        if t1 <= t0:
            continue
        ranges.append(
            {
                "eid": e["eid"],
                "t0": t0,
                "t1": t1,
                "detected_utc": _utc(row["start_utc"], e["detected_ms"]),
                "closed_utc": _utc(row["start_utc"], e["closed_ms"]),
                "reason": e["reason"],
                "reaction": e["reaction"],
            }
        )
    return ranges


def _note_item(db: Database, row: sqlite3.Row, ranges: list[dict] | None = None) -> dict:
    job = _latest_job(db, row["sid"])
    if ranges is None:
        ranges = dozed_ranges(db, row)
    return {
        "sid": row["sid"],
        "title": row["title"] or _default_title(row["start_utc"]),
        "started_utc": row["start_utc"],
        "ended_utc": row["end_utc"],
        "duration_ms": row["samples"] * 1000 // config.SAMPLE_RATE,
        "status": _status(job),
        "variant": job["variant"] if job is not None else None,
        "seen": bool(row["seen"]),
        "dozed_count": len(ranges),
        "job": job_view(job),
    }


# A note exists once the session's recording is sealed; a session still being recorded has none.
_NOTE_SQL = (
    "SELECT s.*, c.cid, c.samples, c.partial, c.start_ms AS clip_start_ms, c.gaps"
    " FROM session s JOIN clip c ON c.sid = s.sid WHERE s.deleting = 0 AND c.sealed = 1"
)


def notes_list(db: Database) -> list[dict]:
    rows = db.all(_NOTE_SQL)
    items = [_note_item(db, r) for r in rows]
    items.sort(key=lambda i: i["started_utc"], reverse=True)  # newest first (FR-28)
    return items


def note_detail(db: Database, sid: str) -> dict:
    gone = db.one("SELECT deleting FROM session WHERE sid = ?", (sid,))
    if gone is None:
        raise ApiError(404, "not_found")
    if gone["deleting"]:
        raise ApiError(410, "deletion_scheduled")
    row = db.one(_NOTE_SQL + " AND s.sid = ?", (sid,))
    if row is None:
        raise ApiError(404, "not_found")
    ranges = dozed_ranges(db, row)
    item = _note_item(db, row, ranges)
    segments = [
        {
            "seg_id": s["seg_id"],
            "t0": s["t0"],
            "t1": s["t1"],
            "text": s["text"],
            "flag": s["flag"],
            # Spoken, at least in part, while the user dozed.
            "dozed": any(s["t0"] < r["t1"] and s["t1"] > r["t0"] for r in ranges),
        }
        for s in db.all("SELECT * FROM segment WHERE cid = ? ORDER BY t0, t1", (row["cid"],))
    ]
    note = db.one("SELECT * FROM note WHERE sid = ?", (sid,))
    item.update(
        {
            "model": note["model"] if note else None,
            "clip": {
                "cid": row["cid"],
                "duration_ms": row["samples"] * 1000 // config.SAMPLE_RATE,
                "start_utc": _utc(row["start_utc"], row["clip_start_ms"]),
                "gaps": json.loads(row["gaps"]),
                "partial": bool(row["partial"]),
                # Opaque: the main process maps it to the authenticated local stream.
                "audio_url": f"{MEDIA_SCHEME}://clip/{row['cid']}",
            },
            "dozed": ranges,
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
        "event_count": int(db.scalar("SELECT COUNT(*) FROM event WHERE sid = ?", (s["sid"],))),
        "recording": s["recording"],
        # "There is something to open": the session has a sealed recording (its note may still be in the making).
        "has_note": db.one("SELECT 1 FROM clip WHERE sid = ? AND sealed = 1", (s["sid"],)) is not None
        and not s["deleting"],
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
    for e in db.all("SELECT * FROM event WHERE sid = ? ORDER BY detected_ms", (sid,)):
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
                "incomplete": bool(e["incomplete"]),
                "observations": int(db.scalar("SELECT COUNT(*) FROM observation WHERE eid = ?", (e["eid"],))),
            }
        )
    clip = db.one("SELECT cid, samples, partial FROM clip WHERE sid = ? AND sealed = 1", (sid,))
    item["intervals"] = intervals
    item["events"] = events
    item["clip"] = (
        {
            "cid": clip["cid"],
            "duration_ms": clip["samples"] * 1000 // config.SAMPLE_RATE,
            "partial": bool(clip["partial"]),
        }
        if clip
        else None
    )
    item["job"] = job_view(_latest_job(db, sid))
    return item
