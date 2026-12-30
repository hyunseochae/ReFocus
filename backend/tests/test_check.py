"""Integration — detection check window (DECISION DEC-043).

A dry run judges frames exactly like a session but leaves nothing behind: no session, no
event, no alert, no push, no microphone. During a session the window only watches."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from refocus import config
from refocus.api import create_app
from refocus.errors import ApiError

from conftest import DOZE_MS

TOKEN = "k" * 48
AUTH = {config.AUTH_HEADER: TOKEN}


@pytest.fixture
def frames(rig):
    """Every preview frame the backend emits, in order."""
    seen: list[dict] = []
    rig.orch.add_listener(lambda kind, payload: seen.append(payload) if kind == "preview" else None)
    return seen


def check(frames) -> dict:
    return frames[-1]["check"]


def nothing_recorded(rig) -> bool:
    return (
        rig.db.scalar("SELECT COUNT(*) FROM session") == 0
        and rig.db.scalar("SELECT COUNT(*) FROM event") == 0
        and rig.db.scalar("SELECT COUNT(*) FROM alert") == 0
        and rig.db.scalar("SELECT COUNT(*) FROM clip") == 0
        and rig.push.sent == []
        and rig.mic.opens == 0
    )


# ----------------------------------------------------------------------------- start / stop
def test_dry_run_needs_a_baseline_and_a_camera(rig):
    rig.db.execute("DELETE FROM baseline")
    with pytest.raises(ApiError) as e:
        rig.orch.check_start()
    assert (e.value.status, e.value.code) == (409, "calibration_required")
    rig.calibrate()
    rig.camera.fail_with = "busy"
    with pytest.raises(ApiError) as e:
        rig.orch.check_start()
    assert e.value.code == "camera_unavailable"
    assert rig.phase == "IDLE" and not rig.camera.is_open


def test_dry_run_opens_only_the_camera_and_stop_releases_it(rig):
    snap = rig.orch.check_start()
    assert snap["phase"] == "CHECKING" and snap["session"] is None
    assert snap["devices"]["camera"]["state"] == "on" and snap["devices"]["mic"]["state"] == "off"
    assert rig.orch.check_start()["phase"] == "CHECKING" and rig.camera.opens == 1  # idempotent
    snap = rig.orch.check_stop()
    assert snap["phase"] == "IDLE" and not rig.camera.is_open
    assert rig.orch.check_stop()["phase"] == "IDLE"  # stopping twice is harmless
    assert nothing_recorded(rig)


def test_a_paused_session_cannot_be_checked(rig):
    rig.start("denied")
    rig.orch.session_action(None, "pause")
    with pytest.raises(ApiError) as e:
        rig.orch.check_start()
    assert (e.value.status, e.value.code) == (409, "invalid_state")
    assert not rig.camera.is_open  # a pause keeps the camera closed


# ----------------------------------------------------------------------------- dry run
def test_dry_run_confirms_like_a_session_but_records_and_sends_nothing(rig, frames):
    rig.orch.check_start()
    rig.run(3_000)
    assert check(frames)["mode"] == "dry_run" and check(frames)["confirmations"] == 0
    assert frames[-1]["r"] == pytest.approx(1.0) and check(frames)["closed_ms"] == 0

    rig.close_eyes(1_000)
    assert check(frames)["level"] == "suspect" and 900 <= check(frames)["closed_ms"] <= 1_000
    rig.close_eyes(1_150)  # past 2.0 s: two seconds of closed eyes confirm nothing any more (DEC-054)
    assert check(frames)["confirmations"] == 0 and 2_000 <= check(frames)["asleep_ms"] <= 2_150
    rig.close_eyes(DOZE_MS - 2_150 + 100)  # a minute in all, plus a frame or two: the stream is throttled
    assert check(frames)["confirmations"] == 1 and check(frames)["last_reason"] == "eye_closure"
    assert rig.phase == "CHECKING"  # never ALERTING
    assert nothing_recorded(rig)

    # No cooldown in a dry run: the next minute can be tried straight away.
    rig.run(1_000)
    assert check(frames)["asleep_ms"] == 0  # eyes open: the count starts from zero
    rig.close_eyes(DOZE_MS + 100)
    assert check(frames)["confirmations"] == 2
    assert check(frames)["cooldown_ms"] == 0 and check(frames)["event_open"] is False
    assert nothing_recorded(rig)


def test_dry_run_reports_why_closed_looking_lids_are_not_counted(rig, frames):
    rig.orch.check_start()
    rig.run(3_000, idle=10_000)
    rig.close_eyes(2_500, idle=0)  # hands on the keyboard
    assert check(frames)["hold"] == "typing" and check(frames)["closed_ms"] == 0 and check(frames)["asleep_ms"] == 0
    assert check(frames)["input_idle_ms"] == 0
    rig.run(1_000, idle=10_000)
    rig.close_eyes(2_500, pitch=12.0, idle=10_000)  # head lowered: the eye is hidden
    assert check(frames)["hold"] == "looking_down" and check(frames)["closed_ms"] == 0
    assert check(frames)["pitch_down_deg"] == pytest.approx(12.0) and check(frames)["asleep_ms"] > 2_000
    rig.run(1_000, idle=10_000)
    rig.run(1_000, turned=True, idle=10_000)
    assert check(frames)["hold"] == "turned" and frames[-1]["valid"] is False
    rig.run(2_100, ear=None, idle=10_000)
    assert check(frames)["face"] == "unrecognized" and frames[-1]["reason"] == "no_face"
    assert check(frames)["confirmations"] == 0
    assert nothing_recorded(rig)


def test_dry_run_reports_the_limits_of_the_current_sensitivity(rig, frames):
    rig.orch.check_start()
    rig.run(500)
    limits = check(frames)["limits"]
    assert check(frames)["sensitivity"] == "standard"
    assert limits == {
        "close_r": config.CLOSE_THRESHOLDS["standard"],
        "open_r": config.REOPEN_RATIO,
        "suspect_ms": config.SUSPECT_MS,
        "confirm_ms": config.SLEEP_CONFIRM_MS,
        "head_low_deg": config.HEAD_LOW_DEG,
        "turned_yaw_deg": config.TURNED_YAW_DEG,
        "input_active_ms": config.INPUT_ACTIVE_MS,
    }
    rig.orch.update_settings({"sensitivity": "high"})
    rig.run(500)
    assert check(frames)["sensitivity"] == "high"
    assert check(frames)["limits"]["close_r"] == config.CLOSE_THRESHOLDS["high"]


def test_the_stream_is_throttled_and_stops_with_the_check(rig, frames):
    rig.orch.check_start()
    rig.run(2_000)  # 40 frames at 50 ms
    assert 18 <= len(frames) <= 21  # PREVIEW_FPS = 10
    rig.orch.check_stop()
    n = len(frames)
    rig.run(1_000)
    assert len(frames) == n


def test_a_forgotten_dry_run_closes_the_camera_by_itself(rig, frames):
    rig.orch.check_start()
    rig.run(config.CHECK_MAX_MS - 1_000, step=500)
    assert rig.phase == "CHECKING" and rig.camera.is_open
    rig.run(1_500, step=500)
    assert rig.phase == "IDLE" and not rig.camera.is_open
    assert nothing_recorded(rig)


def test_sleep_and_camera_loss_end_a_dry_run(rig):
    rig.orch.check_start()
    assert rig.orch.power_suspend()["phase"] == "IDLE" and not rig.camera.is_open
    rig.orch.check_start()
    rig.orch.on_camera_error("read_failed")
    snap = rig.orch.snapshot()
    assert snap["phase"] == "IDLE" and not rig.camera.is_open
    assert [e["code"] for e in snap["errors"]] == ["camera_disconnected"]
    assert nothing_recorded(rig)


def test_calibration_takes_the_camera_over_from_a_dry_run(rig):
    rig.orch.check_start()
    snap = rig.orch.calibration_prepare()
    assert snap["phase"] == "CALIBRATING" and rig.orch.check.detector is None
    rig.orch.calibration_cancel()


# ----------------------------------------------------------------------------- with a session
def test_starting_a_session_ends_the_dry_run_and_the_window_keeps_watching(rig, frames):
    rig.orch.check_start()
    rig.run(1_000)
    snap = rig.start("denied")
    assert snap["phase"] == "MONITORING" and rig.orch.check.detector is None
    assert rig.camera.opens == 2 and rig.camera.is_open
    rig.run(1_000)
    assert check(frames)["mode"] == "session"


def test_watching_a_session_changes_nothing_about_it(rig, frames):
    rig.start("denied")
    rig.run(1_000)
    assert frames == []  # nobody is watching: no landmark stream during a session
    snap = rig.orch.check_start()
    assert snap["phase"] == "MONITORING" and rig.camera.opens == 1
    rig.run(2_000)
    assert check(frames)["mode"] == "session" and check(frames)["confirmations"] == 0

    rig.close_eyes(DOZE_MS)  # a real confirmation: the session alerts as usual
    assert rig.phase == "ALERTING" and len(rig.events()) == 1 and len(rig.push.sent) == 1
    assert check(frames)["confirmations"] == 1 and check(frames)["last_reason"] == "eye_closure"
    rig.close_eyes(200)
    assert check(frames)["event_open"] is True

    snap = rig.orch.check_stop()  # closing the window leaves the session alone
    assert snap["phase"] == "ALERTING" and rig.camera.is_open
    n = len(frames)
    rig.close_eyes(500)
    assert len(frames) == n


def test_the_cooldown_after_an_event_is_visible_in_the_window(rig, frames):
    rig.start("denied")
    rig.orch.check_start()
    rig.run(3_000)
    rig.close_eyes(DOZE_MS)
    rig.orch.ack(rig.orch.event.eid, "awake", "cmd-1")
    rig.run(1_000)
    assert rig.phase == "MONITORING"
    assert 58_000 <= check(frames)["cooldown_ms"] <= 60_000 and check(frames)["event_open"] is False


# ----------------------------------------------------------------------------- API
def test_check_routes(rig):
    with TestClient(create_app(rig.orch, TOKEN), headers=AUTH) as client:
        assert client.post("/check/start").json()["phase"] == "CHECKING"
        assert client.get("/state").json()["phase"] == "CHECKING"
        assert client.post("/check/stop").json()["phase"] == "IDLE"
        assert client.post("/check/explode").status_code == 404
    with TestClient(create_app(rig.orch, TOKEN)) as anon:
        assert anon.post("/check/start").status_code == 401
    assert rig.phase == "IDLE" and not rig.camera.is_open
