"""Integration — deletion, quota, retention, crash recovery. T-31, T-33, T-35."""

from __future__ import annotations

import sys
from datetime import timedelta

import pytest

from refocus import config, views
from refocus.clock import iso
from refocus.errors import ApiError

from test_jobs import good_note, ops, record_event, transcribed


@pytest.fixture
def ready(rig):
    rig.secrets.set("openai_api_key", "sk-test-0000000000000000")
    rig.executor.transcribe = transcribed
    rig.executor.summarize = good_note
    return rig


def restart(rig):
    """A new backend process on the same data directory (no clean shutdown of the old one)."""
    rig.camera.close()
    rig.mic.close()
    rig.orch = rig._make()
    rig.orch.startup()
    return rig.orch


def content_counts(rig) -> dict:
    return {t: rig.db.scalar(f"SELECT COUNT(*) FROM {t}") for t in ("event", "clip", "segment", "note", "job", "alert")}


# ----------------------------------------------------------------------------- T-31
def test_t31_single_delete_removes_wav_transcript_note_and_survives_restart(ready):
    rig = ready
    rig.start(external=True)
    keep, gone = record_event(rig, 2)
    path = rig.paths.clips / rig.db.one("SELECT path FROM clip WHERE eid = ?", (gone,))["path"]
    assert path.is_file()
    result = rig.orch.delete("event", gone)
    assert result == {"accepted": True, "pending_files": 0}
    assert not path.exists()
    with pytest.raises(ApiError) as e:
        views.note_detail(rig.db, gone)
    assert e.value.status == 404
    assert [n["eid"] for n in views.notes_list(rig.db)] == [keep]
    # The materials are gone; the history record (time, alert history) stays with its session.
    assert content_counts(rig) == {"event": 2, "clip": 1, "segment": 3, "note": 1, "job": 1, "alert": 6}
    record = next(e for e in views.history_detail(rig.db, rig.orch.session.sid)["events"] if e["eid"] == gone)
    assert record["clip"] is None and record["job"] is None and record["has_note"] is False
    assert record["reaction"] == "direct" and len(record["alerts"]) == 3
    assert rig.orch.snapshot()["unseen_notes"] == 1
    rig.orch.session_action(None, "stop")
    restart(rig)
    rig.run(2_000, frames=False)
    assert content_counts(rig)["clip"] == 1 and len(list(rig.paths.clips.iterdir())) == 1
    assert rig.db.scalar("SELECT COUNT(*) FROM note") == 1  # nothing came back after the restart


def test_t31_late_worker_result_is_not_committed_after_delete(ready):
    rig = ready
    rig.executor.hold = True
    rig.start(external=True)
    (eid,) = record_event(rig)
    assert rig.jobs()[0]["phase"] == "TRANSCRIBING"
    rig.orch.delete("event", eid)
    rig.executor.release()  # the transcription finishes after the delete
    rig.run(1_000)
    assert content_counts(rig) == {"event": 1, "clip": 0, "segment": 0, "note": 0, "job": 0, "alert": 3}
    assert ops(rig) == ["transcribe"]  # and no summary request follows
    assert list(rig.paths.clips.iterdir()) == []


@pytest.mark.skipif(sys.platform != "win32", reason="open files are only undeletable on Windows")
def test_t31_locked_file_waits_and_is_removed_on_restart(ready):
    rig = ready
    rig.start()
    (eid,) = record_event(rig)
    path = rig.paths.clips / rig.db.one("SELECT path FROM clip WHERE eid = ?", (eid,))["path"]
    handle = open(path, "rb")  # e.g. the player still holds the file
    try:
        result = rig.orch.delete("event", eid)
        assert result["pending_files"] == 1 and path.exists()
        assert content_counts(rig)["clip"] == 0  # no longer reachable through the app
        with pytest.raises(ApiError):
            views.note_detail(rig.db, eid)
    finally:
        handle.close()
    rig.orch.session_action(None, "stop")
    restart(rig)
    assert not path.exists() and rig.db.scalar("SELECT COUNT(*) FROM pending_delete") == 0


def test_t31_session_and_all_scopes(ready):
    rig = ready
    rig.start(external=True)
    record_event(rig)
    sid = rig.orch.session.sid
    with pytest.raises(ApiError) as e:
        rig.orch.delete("session", sid)  # the active session cannot be deleted
    assert e.value.status == 409
    with pytest.raises(ApiError):
        rig.orch.delete("all")
    rig.orch.session_action(None, "stop")
    rig.start(external=True)
    record_event(rig)
    rig.orch.session_action(None, "stop")
    assert rig.db.scalar("SELECT COUNT(*) FROM session") == 2
    rig.orch.delete("session", sid)
    assert rig.db.scalar("SELECT COUNT(*) FROM session") == 1 and content_counts(rig)["event"] == 1
    rig.orch.delete("all")
    assert rig.db.scalar("SELECT COUNT(*) FROM session") == 0
    assert content_counts(rig) == {"event": 0, "clip": 0, "segment": 0, "note": 0, "job": 0, "alert": 0}
    assert list(rig.paths.clips.iterdir()) == []
    assert rig.orch.snapshot()["calibration"]["has_baseline"] is True  # settings and baseline stay
    with pytest.raises(ApiError) as e:
        rig.orch.delete("event", "missing")
    assert e.value.status == 404


def test_t31_deleted_audio_is_refused(ready):
    from fastapi.testclient import TestClient

    from refocus.api import create_app

    rig = ready
    rig.start()
    (eid,) = record_event(rig)
    cid = rig.db.one("SELECT cid FROM clip WHERE eid = ?", (eid,))["cid"]
    client = TestClient(create_app(rig.orch, "t" * 40), headers={config.AUTH_HEADER: "t" * 40})
    assert client.get(f"/clips/{cid}/audio").status_code == 200
    rig.db.execute("UPDATE event SET deleting = 1 WHERE eid = ?", (eid,))  # deletion scheduled
    assert client.get(f"/clips/{cid}/audio").status_code == 410
    assert client.get(f"/notes/{eid}").status_code == 410
    rig.orch.storage.delete_events([eid], rig.orch.jobs)
    assert client.get(f"/clips/{cid}/audio").status_code == 404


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
def test_t33_write_is_refused_below_the_limits(ready, free, used, blocked):
    rig = ready
    rig.orch.storage.free_bytes_override = free
    rig.orch.storage.used_bytes_override = used
    snap = rig.start()
    if blocked:
        assert snap["storage"]["blocked"] is True and snap["storage"]["reason"] == blocked
        assert snap["devices"]["mic"]["reason"] == "storage_blocked" and rig.mic.opens == 0
        assert "storage_blocked" in [e["code"] for e in snap["errors"]]
    rig.run(3_000)
    rig.close_eyes(2_050)
    assert rig.phase == "ALERTING"  # detection is unaffected
    rig.orch.ack(rig.orch.event.eid, "awake", "c")
    rig.run(600)
    assert len(rig.clips()) == (0 if blocked else 1)


def test_t33_space_running_out_mid_session_stops_preservation_only(ready):
    rig = ready
    rig.start()
    record_event(rig)
    assert len(rig.clips()) == 1
    rig.orch.storage.free_bytes_override = config.MIN_FREE_BYTES - 1
    rig.run(61_000, step=200)
    rig.close_eyes(2_050)
    assert rig.phase == "ALERTING"
    rig.orch.ack(rig.orch.event.eid, "awake", "c2")
    rig.run(600)
    assert len(rig.clips()) == 1 and len(rig.events()) == 2  # the earlier note is not evicted
    assert "storage_blocked" in [e["code"] for e in rig.orch.snapshot()["errors"]]


def test_t33_retention_removes_expired_content_only(ready):
    rig = ready
    rig.start(external=True)
    old, fresh = record_event(rig, 2)
    stale = iso(rig.clock.utc_now() - timedelta(days=8))
    rig.db.execute("UPDATE clip SET created_utc = ? WHERE eid = ?", (stale, old))
    old_path = rig.paths.clips / rig.db.one("SELECT path FROM clip WHERE eid = ?", (old,))["path"]
    removed = rig.orch.storage.expire(7, rig.orch.jobs)
    assert removed == 1 and not old_path.exists()
    assert [n["eid"] for n in views.notes_list(rig.db)] == [fresh]
    assert rig.db.scalar("SELECT COUNT(*) FROM note") == 1 and rig.db.scalar("SELECT COUNT(*) FROM segment") == 3
    assert len(rig.events()) == 2  # the history record itself is kept
    assert rig.orch.storage.expire(7, rig.orch.jobs) == 0
    rig.orch.update_settings({"retention_days": 30})
    assert rig.orch.storage.expire(30, rig.orch.jobs) == 0


# ----------------------------------------------------------------------------- T-35
def test_t35_crash_while_writing_is_recovered_safely(ready):
    rig = ready
    rig.start(external=True)
    sid = rig.orch.session.sid
    record_event(rig)
    rig.run(61_000, step=200)
    rig.close_eyes(2_050)  # an event is open and being recorded when the app dies
    open_eid = rig.orch.event.eid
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
    names = sorted(p.name for p in rig.paths.clips.iterdir())
    assert len(names) == 1 and names[0].endswith(".wav")  # temp and orphan files are gone
    detail = views.history_detail(rig.db, sid)
    broken = next(e for e in detail["events"] if e["eid"] == open_eid)
    assert broken["incomplete"] is True and broken["reaction"] == "interrupted"
    assert broken["awake_ms"] is None and broken["clip"] is None and broken["has_note"] is False
    assert views.history_list(rig.db)[0]["status"] == "interrupted"


def test_t35_job_checkpoints_after_restart(ready):
    rig = ready
    rig.executor.hold = True
    rig.start(external=True)
    a, b, c = record_event(rig, 3)
    rig.db.execute("UPDATE job SET phase = 'SUMMARIZING', transcribed = 1 WHERE eid = ?", (b,))
    clip_c = rig.db.one("SELECT path FROM clip WHERE eid = ?", (c,))
    with open(rig.paths.clips / clip_c["path"], "r+b") as f:  # the sealed file got damaged
        f.seek(100)
        f.write(b"\x00\x01\x02\x03")
    rig.executor.shutdown()
    restart(rig)
    jobs = {j["eid"]: j for j in rig.jobs()}
    assert jobs[a]["phase"] == "PENDING"  # was transcribing: redone from the sealed file
    assert (jobs[b]["phase"], jobs[b]["failed_stage"], jobs[b]["error_code"]) == ("FAILED", "SUMMARIZING", "interrupted")
    assert (jobs[c]["phase"], jobs[c]["error_code"]) == ("FAILED", "clip_corrupt")
    assert rig.db.one("SELECT incomplete FROM event WHERE eid = ?", (c,))["incomplete"] == 1


def test_t35_clean_start_reports_nothing(ready):
    rig = ready
    rig.start()
    rig.run(1_000)
    rig.orch.session_action(None, "stop")
    orch = restart(rig)
    snap = orch.snapshot()
    assert snap["notice"] is None and snap["errors"] == []


def test_t31_delete_during_the_clip_write_does_not_resurrect_the_file(ready):
    """The WAV is still being written when the user deletes the event."""
    rig = ready
    rig.start()
    rig.run(3_000)
    rig.close_eyes(2_050)
    eid = rig.orch.event.eid
    rig.orch.ack(eid, "awake", "c")
    task = rig.orch._seals[0]
    audio = task.recorder.cut(task.end_ms)
    rig.orch._seals.clear()
    rig.orch.delete("event", eid)  # lands before the writer reports back
    rig.orch._write_clip(task, audio, "f" * 32, 0)
    assert rig.clips() == [] and list(rig.paths.clips.iterdir()) == [] and rig.jobs() == []


def test_t31_interrupted_single_delete_finishes_on_restart(ready):
    rig = ready
    rig.start(external=True)
    (eid,) = record_event(rig)
    rig.db.execute("UPDATE event SET deleting = 1 WHERE eid = ?", (eid,))  # the app died mid-delete
    rig.orch.session_action(None, "stop")
    restart(rig)
    assert content_counts(rig) == {"event": 1, "clip": 0, "segment": 0, "note": 0, "job": 0, "alert": 3}
    assert list(rig.paths.clips.iterdir()) == []
    assert rig.db.one("SELECT deleting, purged FROM event")["purged"] == 1
