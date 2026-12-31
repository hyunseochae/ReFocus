"""Integration — deletion, quota, retention, crash recovery, schema 1 -> 2. T-31, T-33, T-35.

Since DECISION DEC-048 the things to delete, expire and recover belong to a session: one
recording, its transcript, its note."""

from __future__ import annotations

import sqlite3
import sys
import wave
from datetime import timedelta

import pytest

from refocus import config, views
from refocus.clock import iso
from refocus.db import Database
from refocus.errors import ApiError
from refocus.storage import Storage

from conftest import DOZE_MS
from test_jobs import good_note, ops, record_sessions, transcribed


@pytest.fixture
def ready(rig):
    rig.secrets.set("openai_api_key", "sk-test-0000000000000000")
    rig.executor.transcribe = transcribed
    rig.executor.summarize = good_note
    return rig


def restart(rig):
    """A new backend process on the same data directory (no clean shutdown of the old one)."""
    rig.crash()
    rig.camera.close()
    rig.mic.close()
    rig.orch = rig._make()
    rig.orch.startup()
    return rig.orch


def content_counts(rig) -> dict:
    return {t: rig.db.scalar(f"SELECT COUNT(*) FROM {t}") for t in ("event", "clip", "segment", "note", "job", "alert")}


def files(rig) -> list[str]:
    return sorted(p.name for p in rig.paths.clips.iterdir())


# ----------------------------------------------------------------------------- T-31
def test_t31_deleting_a_note_removes_wav_transcript_note_and_survives_restart(ready):
    rig = ready
    rig.start(external=True)
    keep, gone = record_sessions(rig, 2)
    path = rig.paths.clips / rig.clip(gone)["path"]
    assert path.is_file()
    result = rig.orch.delete("note", gone)
    assert result == {"accepted": True, "pending_files": 0}
    assert not path.exists()
    with pytest.raises(ApiError) as e:
        views.note_detail(rig.db, gone)
    assert e.value.status == 404
    assert [n["sid"] for n in views.notes_list(rig.db)] == [keep]
    # The materials are gone; the history record (times, events, alert history) stays.
    assert content_counts(rig) == {"event": 2, "clip": 1, "segment": 3, "note": 1, "job": 1, "alert": 6}
    record = views.history_detail(rig.db, gone)
    assert record["clip"] is None and record["job"] is None and record["has_note"] is False
    assert record["events"][0]["reaction"] == "direct" and len(record["events"][0]["alerts"]) == 3
    assert rig.db.one("SELECT purged, deleting FROM session WHERE sid = ?", (gone,))["purged"] == 1
    assert rig.orch.snapshot()["unseen_notes"] == 1
    restart(rig)
    rig.run(2_000, frames=False)
    assert content_counts(rig)["clip"] == 1 and len(files(rig)) == 1
    assert rig.db.scalar("SELECT COUNT(*) FROM note") == 1  # nothing came back after the restart


def test_t31_late_worker_result_is_not_committed_after_delete(ready):
    rig = ready
    rig.executor.hold = True
    rig.start(external=True)
    (sid,) = record_sessions(rig)
    assert rig.jobs()[0]["phase"] == "TRANSCRIBING"
    rig.orch.delete("note", sid)
    rig.executor.release()  # the transcription finishes after the delete
    rig.run(1_000, frames=False)
    assert content_counts(rig) == {"event": 1, "clip": 0, "segment": 0, "note": 0, "job": 0, "alert": 3}
    assert ops(rig) == ["transcribe"]  # and no summary request follows
    assert files(rig) == []


@pytest.mark.skipif(sys.platform != "win32", reason="open files are only undeletable on Windows")
def test_t31_locked_file_waits_and_is_removed_on_restart(ready):
    rig = ready
    rig.start()
    (sid,) = record_sessions(rig)
    path = rig.paths.clips / rig.clip(sid)["path"]
    handle = open(path, "rb")  # e.g. the player still holds the file
    try:
        result = rig.orch.delete("note", sid)
        assert result["pending_files"] == 1 and path.exists()
        assert content_counts(rig)["clip"] == 0  # no longer reachable through the app
        with pytest.raises(ApiError):
            views.note_detail(rig.db, sid)
    finally:
        handle.close()
    restart(rig)
    assert not path.exists() and rig.db.scalar("SELECT COUNT(*) FROM pending_delete") == 0


def test_t31_session_and_all_scopes(ready):
    rig = ready
    rig.start(external=True)
    rig.run(3_000)
    rig.doze()
    sid = rig.orch.session.sid
    for scope in ("note", "session"):
        with pytest.raises(ApiError) as e:
            rig.orch.delete(scope, sid)  # the running session cannot be deleted, nor its recording
        assert e.value.status == 409
    with pytest.raises(ApiError):
        rig.orch.delete("all")
    assert rig.orch.session.recorder.samples > 0  # and it is still being recorded
    rig.stop()
    record_sessions(rig)
    assert rig.db.scalar("SELECT COUNT(*) FROM session") == 2
    rig.orch.delete("session", sid)
    assert rig.db.scalar("SELECT COUNT(*) FROM session") == 1 and content_counts(rig)["event"] == 1
    assert len(files(rig)) == 1
    rig.orch.delete("all")
    assert rig.db.scalar("SELECT COUNT(*) FROM session") == 0
    assert content_counts(rig) == {"event": 0, "clip": 0, "segment": 0, "note": 0, "job": 0, "alert": 0}
    assert files(rig) == []
    assert rig.orch.snapshot()["calibration"]["has_baseline"] is True  # settings and baseline stay
    with pytest.raises(ApiError) as e:
        rig.orch.delete("note", "missing")
    assert e.value.status == 404
    with pytest.raises(ApiError) as e:
        rig.orch.delete("event", "anything")  # an event owns nothing that could be deleted on its own
    assert e.value.status == 422


def test_t31_deleted_audio_is_refused(ready):
    from fastapi.testclient import TestClient

    from refocus.api import create_app

    rig = ready
    rig.start()
    (sid,) = record_sessions(rig)
    cid = rig.clip(sid)["cid"]
    client = TestClient(create_app(rig.orch, "t" * 40), headers={config.AUTH_HEADER: "t" * 40})
    assert client.get(f"/clips/{cid}/audio").status_code == 200
    rig.db.execute("UPDATE session SET deleting = 1 WHERE sid = ?", (sid,))  # deletion scheduled
    assert client.get(f"/clips/{cid}/audio").status_code == 410
    assert client.get(f"/notes/{sid}").status_code == 410
    rig.orch.storage.purge_materials([sid], rig.orch.jobs)
    assert client.get(f"/clips/{cid}/audio").status_code == 404
    assert client.get(f"/notes/{sid}").status_code == 404


def test_t31_audio_of_a_session_still_being_recorded_is_not_served(ready):
    from fastapi.testclient import TestClient

    from refocus.api import create_app

    rig = ready
    rig.start()
    rig.run(3_000)
    cid = rig.orch.session.cid
    client = TestClient(create_app(rig.orch, "t" * 40), headers={config.AUTH_HEADER: "t" * 40})
    assert client.get(f"/clips/{cid}/audio").status_code == 404  # only a sealed recording has an address
    assert client.get(f"/notes/{rig.orch.session.sid}").status_code == 404


def test_t31_delete_during_the_sealing_does_not_resurrect_the_file(ready):
    """The recording is still being sealed (off the lock) when the user deletes the note."""
    rig = ready
    rig.start()
    sid = rig.orch.session.sid
    rig.run(3_000)
    pending: list[tuple] = []
    rig.orch._seal_file = lambda *args: pending.append(args)  # the I/O pool has not got to it yet
    rig.stop()
    assert len(pending) == 1 and rig.clip(sid)["sealed"] == 0
    rig.orch.delete("note", sid)  # lands before the sealed file reports back
    del rig.orch._seal_file
    rig.orch._seal_file(*pending[0])
    assert rig.clips() == [] and files(rig) == [] and rig.jobs() == []


def test_t31_interrupted_note_delete_finishes_on_restart(ready):
    rig = ready
    rig.start(external=True)
    (sid,) = record_sessions(rig)
    rig.db.execute("UPDATE session SET deleting = 1 WHERE sid = ?", (sid,))  # the app died mid-delete
    restart(rig)
    assert content_counts(rig) == {"event": 1, "clip": 0, "segment": 0, "note": 0, "job": 0, "alert": 3}
    assert files(rig) == []
    row = rig.db.one("SELECT deleting, purged FROM session")
    assert (row["deleting"], row["purged"]) == (0, 1)


# ----------------------------------------------------------------------------- T-33
@pytest.mark.parametrize(
    "free,used,blocked",
    [
        (config.MIN_FREE_BYTES + 50_000_000, 0, None),
        (config.MIN_FREE_BYTES - 1, 0, "low_disk"),
        (10**12, config.QUOTA_BYTES + 1, "quota"),
        (10**12, config.QUOTA_BYTES - 50_000_000, None),
    ],
)
def test_t33_recording_is_refused_below_the_limits(ready, free, used, blocked):
    rig = ready
    rig.orch.storage.free_bytes_override = free
    rig.orch.storage.used_bytes_override = used
    snap = rig.start()
    if blocked:
        assert snap["storage"]["blocked"] is True and snap["storage"]["reason"] == blocked
        assert snap["devices"]["mic"]["reason"] == "storage_blocked" and rig.mic.opens == 0
        assert "storage_blocked" in [e["code"] for e in snap["errors"]]
        assert snap["session"]["recorded_ms"] is None and files(rig) == []
    rig.run(3_000)
    rig.close_eyes(DOZE_MS)
    assert rig.phase == "ALERTING"  # detection is unaffected
    rig.orch.ack(rig.orch.event.eid, "awake", "c")
    rig.stop()
    assert len(rig.clips()) == (0 if blocked else 1)


def test_t33_space_running_out_mid_session_stops_recording_only(ready):
    rig = ready
    rig.start()
    (earlier,) = record_sessions(rig)
    rig.start()
    sid = rig.orch.session.sid
    rig.run(8_000)
    rig.orch.storage.free_bytes_override = config.MIN_FREE_BYTES - 1
    rig.run(6_000)  # noticed at the next checkpoint (every 5 s)
    snap = rig.orch.snapshot()
    assert snap["devices"]["mic"] == {"state": "off", "name": rig.mic.name, "reason": "storage_blocked"}
    assert "storage_blocked" in [e["code"] for e in snap["errors"]] and not rig.mic.is_open
    recorded = rig.orch.session.recorder.samples
    assert 8_000 * 16 <= recorded <= 14_000 * 16
    rig.run(10_000)
    assert rig.orch.session.recorder.samples == recorded  # nothing more is written
    rig.doze()
    assert len(rig.events()) == 2  # detection goes on
    rig.stop()
    assert rig.clip(sid)["samples"] == recorded and rig.clip(sid)["sealed"] == 1  # what was recorded is kept
    assert (rig.paths.clips / rig.clip(earlier)["path"]).is_file()  # and nothing older was evicted to make room


def test_t33_retention_removes_expired_content_only(ready):
    rig = ready
    rig.start(external=True)
    old, fresh = record_sessions(rig, 2)
    stale = iso(rig.clock.utc_now() - timedelta(days=8))
    rig.db.execute("UPDATE clip SET created_utc = ? WHERE sid = ?", (stale, old))
    old_path = rig.paths.clips / rig.clip(old)["path"]
    removed = rig.orch.storage.expire(7, rig.orch.jobs)
    assert removed == 1 and not old_path.exists()
    assert [n["sid"] for n in views.notes_list(rig.db)] == [fresh]
    assert rig.db.scalar("SELECT COUNT(*) FROM note") == 1 and rig.db.scalar("SELECT COUNT(*) FROM segment") == 3
    assert len(rig.events()) == 2 and rig.db.scalar("SELECT COUNT(*) FROM session") == 2  # the history is kept
    assert rig.orch.storage.expire(7, rig.orch.jobs) == 0
    rig.orch.update_settings({"retention_days": 30})
    assert rig.orch.storage.expire(30, rig.orch.jobs) == 0


def test_t33_a_session_still_being_recorded_is_never_expired(ready):
    rig = ready
    rig.start()
    sid = rig.orch.session.sid
    rig.run(3_000)
    rig.db.execute("UPDATE clip SET created_utc = ? WHERE sid = ?", (iso(rig.clock.utc_now() - timedelta(days=40)), sid))
    assert rig.orch.storage.expire(1, rig.orch.jobs) == 0
    rig.run(1_000)
    assert rig.orch.session.recorder.samples == 4_000 * 16


# ----------------------------------------------------------------------------- T-35
def test_t35_a_crash_mid_lecture_keeps_the_recording_made_so_far(ready):
    rig = ready
    rig.start(external=True)
    sid = rig.orch.session.sid
    rig.run(12_000)  # two checkpoints have gone to the DB
    rig.close_eyes(DOZE_MS)  # an event is open when the app dies
    open_eid = rig.orch.event.eid
    written = rig.orch.session.recorder.samples
    (rig.paths.clips / "0123abcd.wav.tmp").write_bytes(b"RIFF....partial")
    (rig.paths.clips / "orphan-without-row.wav").write_bytes(b"RIFF")
    mic_opens = rig.mic.opens

    orch = restart(rig)  # no shutdown() of the old instance = unclean exit
    snap = orch.snapshot()
    assert snap["phase"] == "IDLE" and snap["session"] is None
    assert rig.mic.opens == mic_opens and not rig.mic.is_open and not rig.camera.is_open  # nothing reopened
    assert snap["notice"]["code"] == "recovered_from_crash"
    assert "crash_recovered" in [e["code"] for e in snap["errors"]]
    session = rig.db.one("SELECT * FROM session WHERE sid = ?", (sid,))
    assert session["status"] == "interrupted" and session["end_utc"] is not None
    assert rig.db.scalar("SELECT COUNT(*) FROM interval WHERE end_ms IS NULL") == 0

    clip = rig.clip(sid)
    assert (clip["sealed"], clip["partial"], clip["samples"]) == (1, 1, written)
    assert files(rig) == [clip["path"]]  # the .part became the recording; temp and orphan files are gone
    with wave.open(str(rig.paths.clips / clip["path"]), "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()) == (16_000, 1, 2, written)

    rig.run(500, frames=False)  # the recovered recording is processed like any other
    assert ops(rig) == ["transcribe", "summarize"]
    detail = views.note_detail(rig.db, sid)
    assert detail["status"] == "ready" and detail["clip"]["partial"] is True
    broken = views.history_detail(rig.db, sid)["events"][0]
    assert broken["eid"] == open_eid and broken["incomplete"] is True and broken["reaction"] == "interrupted"
    assert broken["awake_ms"] is None
    assert views.history_list(rig.db)[0]["status"] == "interrupted"


@pytest.mark.parametrize("renamed", [True, False], ids=["after-the-rename", "before-the-rename"])
def test_t35_a_stopped_session_whose_sealing_was_cut_off_keeps_its_whole_recording(ready, renamed):
    """Quit right after stopping a long lecture: the backend can be gone before the sealed
    file is recorded. The recording is whole — it is neither dropped nor called cut short."""
    rig = ready
    rig.executor.hold = True  # the job has not run yet
    rig.start(external=True)
    sid = rig.record_session(8_000)
    clip = rig.clip(sid)
    samples, sha = clip["samples"], clip["sha256"]
    final = rig.paths.clips / clip["path"]
    if not renamed:
        final.rename(final.with_name(final.name + ".part"))
    with rig.db.tx():  # as it was before the sealing reported back
        rig.db.execute("DELETE FROM job WHERE sid = ?", (sid,))
        rig.db.execute("UPDATE clip SET sealed = 0, sha256 = NULL, bytes = 0 WHERE sid = ?", (sid,))
    rig.executor.shutdown()
    rig.executor.hold = False

    orch = restart(rig)
    assert orch.snapshot()["notice"] is None  # the session had ended: this was no crash
    clip = rig.clip(sid)
    assert (clip["sealed"], clip["partial"], clip["samples"], clip["sha256"]) == (1, 0, samples, sha)
    assert files(rig) == [clip["path"]]
    with wave.open(str(final), "rb") as w:
        assert w.getnframes() == samples

    rig.run(500, frames=False)
    detail = views.note_detail(rig.db, sid)
    assert detail["status"] == "ready" and detail["clip"]["partial"] is False and detail["dozed_count"] == 1


def test_t35_a_crash_before_any_sound_leaves_no_recording(ready):
    rig = ready
    snap = rig.orch.start_session("permitted", False)  # the microphone opened but delivered nothing yet
    assert snap["session"]["recorded_ms"] == 0
    assert len(files(rig)) == 1 and files(rig)[0].endswith(".wav.part")
    restart(rig)
    assert rig.clips() == [] and files(rig) == [] and rig.jobs() == []


def test_t35_a_crash_of_a_detection_only_session_has_nothing_to_seal(ready):
    rig = ready
    rig.start(recording="unknown")
    rig.run(8_000)
    orch = restart(rig)
    assert orch.snapshot()["notice"]["code"] == "recovered_from_crash"
    assert rig.clips() == [] and files(rig) == [] and views.notes_list(rig.db) == []


def test_t35_the_crash_report_goes_once_it_has_been_read(ready):
    """DEC-057: after a recovered crash nothing is left to put right, so the report leaves the
    error list, with the notice that says the same, when the user has read it. What happened
    stays in the record."""
    rig = ready
    rig.start(recording="unknown")
    rig.run(8_000)
    orch = restart(rig)
    assert [e["code"] for e in orch.snapshot()["errors"]] == ["crash_recovered"]

    published: list[dict] = []
    orch.add_listener(lambda kind, payload: published.append(payload) if kind == "snapshot" else None)
    assert orch.dismiss_error("crash_recovered") == {"ok": True}
    assert published and published[-1]["errors"] == [] and published[-1]["notice"] is None  # the UI is told
    snap = orch.snapshot()
    assert snap["errors"] == [] and snap["notice"] is None
    assert orch.dismiss_error("crash_recovered") == {"ok": True}  # read again: nothing more to do
    assert views.history_list(rig.db)[0]["status"] == "interrupted"


def test_a_problem_that_still_stands_is_not_read_away(ready):
    """DEC-057: only a report of something already over is acknowledged by reading it."""
    rig = ready
    rig.calibrate()
    rig.camera.fail_with = "no_device"
    with pytest.raises(ApiError):
        rig.orch.start_session("unknown", False)
    assert "camera_disconnected" in [e["code"] for e in rig.orch.snapshot()["errors"]]
    for code in ("camera_disconnected", "no_such_error"):
        with pytest.raises(ApiError) as e:
            rig.orch.dismiss_error(code)
        assert (e.value.status, e.value.code) == (409, "invalid_state")
    assert "camera_disconnected" in [e["code"] for e in rig.orch.snapshot()["errors"]]


def test_t35_job_checkpoints_after_restart(ready):
    rig = ready
    rig.executor.hold = True
    rig.start(external=True)
    a, b, c = record_sessions(rig, 3)
    rig.db.execute("UPDATE job SET phase = 'SUMMARIZING', transcribed = 1 WHERE sid = ?", (b,))
    with open(rig.paths.clips / rig.clip(c)["path"], "r+b") as f:  # the sealed file got damaged
        f.seek(100)
        f.write(b"\x00\x01\x02\x03")
    rig.executor.shutdown()
    restart(rig)
    jobs = {j["sid"]: j for j in rig.jobs()}
    assert jobs[a]["phase"] == "PENDING"  # was transcribing: redone from the sealed file
    assert (jobs[b]["phase"], jobs[b]["failed_stage"], jobs[b]["error_code"]) == ("FAILED", "SUMMARIZING", "interrupted")
    assert (jobs[c]["phase"], jobs[c]["error_code"]) == ("FAILED", "clip_corrupt")


def test_t35_clean_start_reports_nothing(ready):
    rig = ready
    rig.start()
    rig.run(1_000)
    rig.stop()
    orch = restart(rig)
    snap = orch.snapshot()
    assert snap["notice"] is None and snap["errors"] == []
    assert rig.clips()[0]["partial"] == 0  # sealed by the stop, not by the recovery


# ----------------------------------------------------------------------------- schema 1 -> 2 (DEC-048)
SCHEMA_V1 = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE session (
  sid TEXT PRIMARY KEY, start_utc TEXT NOT NULL, end_utc TEXT,
  status TEXT NOT NULL CHECK (status IN ('active','stopped','interrupted')),
  recording TEXT NOT NULL CHECK (recording IN ('permitted','denied','unknown')),
  buffer_min INTEGER NOT NULL, simulated INTEGER NOT NULL DEFAULT 0,
  last_alive_ms INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE event (
  eid TEXT PRIMARY KEY, sid TEXT NOT NULL REFERENCES session(sid) ON DELETE CASCADE,
  detected_ms INTEGER NOT NULL, closed_ms INTEGER, reason TEXT NOT NULL, reaction TEXT,
  title TEXT, seen INTEGER NOT NULL DEFAULT 0, incomplete INTEGER NOT NULL DEFAULT 0,
  deleting INTEGER NOT NULL DEFAULT 0, purged INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE clip (
  cid TEXT PRIMARY KEY, eid TEXT NOT NULL UNIQUE REFERENCES event(eid) ON DELETE CASCADE,
  path TEXT NOT NULL, start_ms INTEGER NOT NULL, samples INTEGER NOT NULL, gaps TEXT NOT NULL,
  detected_at_ms INTEGER NOT NULL, sha256 TEXT NOT NULL, bytes INTEGER NOT NULL,
  partial INTEGER NOT NULL DEFAULT 0, created_utc TEXT NOT NULL
);
CREATE TABLE segment (
  seg_id TEXT PRIMARY KEY, cid TEXT NOT NULL REFERENCES clip(cid) ON DELETE CASCADE,
  t0 INTEGER NOT NULL, t1 INTEGER NOT NULL, text TEXT NOT NULL, flag TEXT NOT NULL
);
CREATE TABLE job (
  jid TEXT PRIMARY KEY, eid TEXT NOT NULL REFERENCES event(eid) ON DELETE CASCADE,
  phase TEXT NOT NULL, failed_stage TEXT, attempt INTEGER NOT NULL DEFAULT 0,
  error_code TEXT, revision INTEGER NOT NULL DEFAULT 1, variant TEXT,
  transcribed INTEGER NOT NULL DEFAULT 0, auto_retries INTEGER NOT NULL DEFAULT 0,
  retry_at_utc TEXT, created_utc TEXT NOT NULL, updated_utc TEXT NOT NULL, UNIQUE (eid, revision)
);
CREATE TABLE note (
  eid TEXT PRIMARY KEY REFERENCES event(eid) ON DELETE CASCADE,
  json TEXT NOT NULL, model TEXT NOT NULL, hidden_count INTEGER NOT NULL DEFAULT 0, created_utc TEXT NOT NULL
);
INSERT INTO meta VALUES ('schema_version', '1');
INSERT INTO settings VALUES ('sensitivity', '"high"'), ('buffer_min', '15'), ('onboarded', 'true');
INSERT INTO session VALUES ('s1', '2026-12-10T01:15:00+00:00', '2026-12-10T01:19:00+00:00', 'stopped', 'permitted', 10, 0, 240000);
INSERT INTO event VALUES ('e1', 's1', 30000, 54000, 'eye_closure', 'estimated', '라운드 로빈', 1, 0, 0, 0);
INSERT INTO event VALUES ('e2', 's1', 120000, 125000, 'eye_closure', 'direct', NULL, 0, 0, 0, 0);
INSERT INTO clip VALUES ('c1', 'e1', 'c1.wav', 0, 480000, '[]', 30000, 'x', 960044, 0, '2026-12-10T01:16:00+00:00');
INSERT INTO clip VALUES ('c2', 'e2', 'c2.wav', 90000, 560000, '[]', 30000, 'y', 1120044, 0, '2026-12-10T01:18:00+00:00');
INSERT INTO segment VALUES ('c1-001', 'c1', 0, 2000, '첫 문장', 'ok');
INSERT INTO job VALUES ('j1', 'e1', 'COMPLETED', NULL, 1, NULL, 1, 'full', 1, 0, NULL, 'a', 'b');
INSERT INTO note VALUES ('e1', '{}', 'm', 0, 'c');
"""


def test_a_schema_1_database_is_taken_over_and_its_event_clips_are_removed(tmp_path, clock):
    from refocus.config import Paths

    paths = Paths(tmp_path / "data", tmp_path / "models")
    paths.ensure()
    raw = sqlite3.connect(paths.db)
    raw.executescript(SCHEMA_V1)
    raw.commit()
    raw.close()
    for name in ("c1.wav", "c2.wav"):
        (paths.clips / name).write_bytes(b"RIFF" + b"\x00" * 100)

    db = Database(paths.db)
    assert db.migrated_from == 1 and db.scalar("SELECT value FROM meta WHERE key = 'schema_version'") == "2"
    # Set aside, nothing deleted yet: the files go first.
    assert db.legacy_tables() == ["legacy_v1_clip", "legacy_v1_job", "legacy_v1_note", "legacy_v1_segment"]
    assert db.scalar("SELECT COUNT(*) FROM legacy_v1_clip") == 2 and (paths.clips / "c1.wav").is_file()
    assert db.scalar("SELECT COUNT(*) FROM clip") == 0  # the schema-2 table, empty

    storage = Storage(db, paths, clock)
    assert storage.recover() is False  # no unclean stop: nothing to report
    assert db.legacy_tables() == [] and list(paths.clips.iterdir()) == []
    # The history and the settings stay.
    assert db.scalar("SELECT COUNT(*) FROM session") == 1 and db.scalar("SELECT COUNT(*) FROM event") == 2
    assert db.get_setting("sensitivity") == "high" and db.get_setting("onboarded") is True
    assert views.notes_list(db) == []
    detail = views.history_detail(db, "s1")
    assert [e["reaction"] for e in detail["events"]] == ["estimated", "direct"] and detail["has_note"] is False
    # New columns work on the old rows.
    db.execute("INSERT INTO clip(cid, sid, path, created_utc) VALUES ('n1', 's1', 'n1.wav', 'now')")
    db.execute("INSERT INTO job(jid, sid, phase, created_utc, updated_utc) VALUES ('j9', 's1', 'PENDING', 'a', 'b')")
    assert db.one("SELECT onset_ms FROM event WHERE eid = 'e1'")["onset_ms"] is None
    db.close()

    again = Database(paths.db)  # the second start has nothing left to take over
    assert again.migrated_from is None and again.legacy_tables() == []
    assert again.scalar("SELECT COUNT(*) FROM clip") == 1
    again.close()


def test_a_fresh_database_starts_at_schema_2(tmp_path):
    db = Database(tmp_path / "new.db")
    assert db.migrated_from is None and db.legacy_tables() == []
    assert db.scalar("SELECT value FROM meta WHERE key = 'schema_version'") == "2"
    db.close()
