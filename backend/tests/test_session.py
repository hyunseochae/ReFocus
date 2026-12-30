"""Integration — session, event, alert and clip lifecycle on a fake clock.
T-01, T-02, T-03, T-04, T-14, T-18, T-19 (logic), T-20, T-21, T-23, T-24, T-32."""

from __future__ import annotations

import json

import numpy as np
import pytest

from refocus import views
from refocus.alerts import ALERT_MESSAGE, PushResult
from refocus.errors import ApiError
from refocus.recording import file_sha256

from conftest import DOZE_MS, EAR_CLOSED, counter_pcm

RATE = 16_000


def confirm(rig, pre_ms: int = 3_000) -> str:
    """Run awake for a while, then close the eyes until the event is confirmed."""
    rig.run(pre_ms)
    rig.close_eyes(DOZE_MS)
    assert rig.phase == "ALERTING"
    return rig.orch.event.eid


# ----------------------------------------------------------------------------- sessions
def test_t01_double_start_opens_exactly_one_session(rig):
    first = rig.start()
    second = rig.orch.start_session("permitted", False)
    assert first["session"]["sid"] == second["session"]["sid"]
    assert rig.db.scalar("SELECT COUNT(*) FROM session") == 1
    assert rig.camera.opens == 1 and rig.mic.opens == 1
    assert second["phase"] == "MONITORING"


def test_t01_missing_calibration_or_camera_blocks_start(rig):
    rig.db.execute("DELETE FROM baseline")
    with pytest.raises(ApiError) as e:
        rig.orch.start_session("permitted", False)
    assert (e.value.status, e.value.code) == (409, "calibration_required")
    rig.calibrate()
    rig.camera.fail_with = "no_device"
    with pytest.raises(ApiError) as e:
        rig.orch.start_session("permitted", False)
    assert e.value.code == "camera_unavailable"
    assert rig.db.scalar("SELECT COUNT(*) FROM session") == 0


def test_t01_recording_not_permitted_starts_without_a_microphone(rig):
    for choice in ("denied", "unknown"):
        snap = rig.start(choice)
        assert snap["devices"]["mic"] == {"state": "off", "name": "test-mic", "reason": "no_consent"}
        assert rig.mic.opens == 0
        rig.orch.session_action(None, "stop")


def test_t01_mic_failure_degrades_to_detection_only(rig):
    rig.mic.fail_with = "no_device"
    snap = rig.start()
    assert snap["phase"] == "MONITORING" and snap["devices"]["mic"]["state"] == "error"
    assert [e["code"] for e in snap["errors"]] == ["mic_disconnected"]


def test_t02_pause_releases_devices_stops_the_clock_and_records_nothing(rig):
    rig.start()
    rig.run(10_000)
    snap = rig.orch.session_action(None, "pause")
    assert snap["phase"] == "PAUSED" and snap["session"]["ticking"] is False
    assert not rig.camera.is_open and not rig.mic.is_open
    rec = rig.orch.session.recorder
    assert rec.samples == 10_000 * 16 and snap["session"]["recorded_ms"] == 10_000  # kept, on disk
    before = rig.orch.snapshot()["session"]["active_ms"]
    assert before == 10_000
    # 30 s paused: frames and samples that still arrive are dropped, time does not accumulate.
    for _ in range(300):
        rig.clock.advance(100)
        rig.orch.on_audio(counter_pcm(0, 1600))
        from refocus.detection import Frame

        rig.orch.on_frame(Frame(t_ms=rig.clock.now_ms(), valid=True, ear=EAR_CLOSED, pitch_deg=0, yaw_deg=0))
        rig.orch.tick()
    assert rec.samples == 10_000 * 16  # nothing is recorded during a pause
    assert rig.orch.snapshot()["session"]["active_ms"] == before
    assert rig.events() == []


def test_t02_pause_with_open_event_ends_it_as_interrupted_and_processes_nothing_yet(rig):
    rig.start()
    eid = confirm(rig)
    rig.run(4_000, ear=EAR_CLOSED)
    rig.orch.session_action(None, "pause")
    ev = rig.events()[0]
    assert ev["eid"] == eid and ev["reaction"] == "interrupted"
    # The session is not over: its one job comes when it stops, not at a pause.
    assert rig.jobs() == [] and rig.clips()[0]["sealed"] == 0 and rig.executor.calls == []


def test_t03_resume_opens_a_new_interval_and_continues_the_same_recording(rig):
    rig.start()
    rig.run(5_000)
    rig.orch.session_action(None, "pause")
    rig.clock.advance(60_000)
    rig.orch.tick()
    snap = rig.resume()
    assert snap["phase"] == "MONITORING"
    eid = confirm(rig, pre_ms=2_000)
    rig.run(3_100)  # stable open eyes -> estimated awake
    sid = rig.orch.session.sid
    rig.stop()
    clip = rig.clip(sid)
    # One file for the session. The minute's break is a gap at 5 s, not a minute of silence.
    assert clip["start_ms"] == 0 and json.loads(clip["gaps"]) == [{"at_ms": 5_000, "duration_ms": 60_000}]
    data = rig.wav_samples(clip)
    assert data.size == clip["samples"] == (5_000 + 2_000 + DOZE_MS + 3_100) * 16
    assert np.array_equal(data, counter_pcm(0, data.size))  # nothing lost or repeated across the pause
    assert len(list(rig.paths.clips.iterdir())) == 1
    intervals = rig.db.all("SELECT * FROM interval ORDER BY begin_ms")
    assert len(intervals) == 2 and intervals[0]["end_ms"] == 5_000 and intervals[1]["begin_ms"] == 65_000
    assert rig.events()[0]["eid"] == eid


def test_t03_resume_is_refused_while_the_camera_is_missing(rig):
    rig.start()
    rig.run(1_000)
    rig.orch.session_action(None, "pause")
    rig.camera.fail_with = "no_device"
    with pytest.raises(ApiError) as e:
        rig.orch.session_action(None, "resume")
    assert e.value.code == "camera_unavailable" and rig.phase == "PAUSED"
    with pytest.raises(ApiError):
        rig.orch.session_action(None, "pause")  # not allowed from PAUSED -> 409


def test_t04_stop_finalises_the_record_and_releases_capture(rig):
    rig.start()
    rig.run(4_000)
    rig.orch.session_action(None, "pause")
    rig.clock.advance(10_000)
    rig.orch.session_action(None, "resume")
    rig.run(6_000, audio=False)
    snap = rig.orch.session_action(None, "stop")
    assert snap["phase"] == "IDLE" and snap["session"] is None
    assert not rig.camera.is_open and not rig.mic.is_open
    row = rig.db.one("SELECT * FROM session")
    assert row["status"] == "stopped" and row["end_utc"] is not None
    from refocus import views

    item = views.history_list(rig.db)[0]
    assert item["active_ms"] == 10_000  # pause excluded: sum of the intervals
    detail = views.history_detail(rig.db, item["sid"])
    assert [i["duration_ms"] for i in detail["intervals"]] == [4_000, 6_000]


def test_t04_stop_closes_an_open_event_as_interrupted_and_queues_the_sessions_one_job(rig):
    rig.executor.hold = True
    rig.start()
    confirm(rig)
    rig.run(3_100)  # awake
    assert rig.jobs() == []  # an event that ended does not start any processing
    rig.run(61_000)
    confirm(rig, pre_ms=0)
    sid = rig.orch.session.sid
    rig.stop()
    events = rig.events()
    assert [e["reaction"] for e in events] == ["estimated", "interrupted"]
    jobs = rig.jobs()
    assert len(jobs) == 1 and jobs[0]["sid"] == sid
    assert jobs[0]["phase"] == "TRANSCRIBING"  # independent of the session that produced it
    assert [r["reaction"] for r in views.note_detail(rig.db, sid)["dozed"]] == ["estimated", "interrupted"]


# ----------------------------------------------------------------------------- events
def test_t14_one_sign_one_event_and_cooldown(rig):
    rig.start()
    eid = confirm(rig)
    rig.close_eyes(5_000)  # still closed: no second event
    assert len(rig.events()) == 1
    rig.run(3_100)
    assert rig.phase == "MONITORING"
    closed_at = rig.clock.now_ms()
    rig.close_eyes(30_000)  # inside the 60 s cooldown
    assert len(rig.events()) == 1
    rig.run(1_000)
    rig.run(60_000 - (rig.clock.now_ms() - closed_at) + 100)
    rig.close_eyes(DOZE_MS)
    ids = [e["eid"] for e in rig.events()]
    assert len(ids) == 2 and len(set(ids)) == 2 and ids[0] == eid


def test_t14_event_row_and_alert_row_are_created_with_the_monotonic_time(rig):
    rig.start()
    origin = rig.orch.session.origin_ms
    eid = confirm(rig)
    ev = rig.events()[0]
    assert ev["detected_ms"] == rig.orch.event.detected_ms - origin
    assert ev["closed_ms"] is None and ev["reason"] == "eye_closure"
    assert rig.alerts(eid)["mobile_1"]["attempted_ms"] == ev["detected_ms"]
    assert rig.push.sent == [ALERT_MESSAGE]


def test_t14_wall_clock_adjustment_does_not_move_ranges(rig):
    rig.start()
    rig.run(5_000)
    rig.clock._origin_utc = rig.clock._origin_utc.replace(year=2031)  # the system clock jumps
    confirm(rig, pre_ms=0)
    rig.run(3_100)
    ev = rig.events()[0]
    # closure seen from 5.05 s -> confirmed a minute later; open eyes from then on, held for 3.0 s
    assert ev["onset_ms"] == 5_050 and ev["detected_ms"] == 5_000 + DOZE_MS
    assert ev["closed_ms"] == ev["detected_ms"] + 3_050


# ----------------------------------------------------------------------------- staged alerts
def test_t18_full_escalation_two_pushes_one_pc_alert(rig):
    rig.start()
    eid = confirm(rig)
    detected = rig.orch.event.detected_ms
    rig.close_eyes(9_900)
    assert len(rig.push.sent) == 1
    rig.close_eyes(200)
    assert len(rig.push.sent) == 2
    rig.close_eyes(9_700)
    assert rig.orch.snapshot()["event"]["pc_alert"] is False
    rig.close_eyes(300)
    snap = rig.orch.snapshot()
    assert snap["event"]["pc_alert"] is True and snap["event"]["stages"]["pc"] == "shown"
    rig.close_eyes(30_000)
    assert len(rig.push.sent) == 2  # never more than two pushes per event
    alerts = rig.alerts(eid)
    origin = rig.orch.session.origin_ms
    assert alerts["mobile_2"]["attempted_ms"] - (detected - origin) == pytest.approx(10_000, abs=50)
    assert alerts["pc"]["attempted_ms"] - (detected - origin) == pytest.approx(20_000, abs=50)


def test_t18_ack_at_19_9s_prevents_the_pc_alert(rig):
    rig.start()
    eid = confirm(rig)
    rig.close_eyes(19_850)
    rig.orch.ack(eid, "awake", "cmd-1")
    rig.close_eyes(5_000)
    assert rig.alerts(eid)["pc"]["provider_status"] == "cancelled"
    assert rig.phase == "MONITORING"
    assert all(s.get("event") is None or not s["event"]["pc_alert"] for s in rig.snapshots)


def test_t18_face_lost_holds_stages_then_only_the_highest_runs(rig):
    rig.start()
    eid = confirm(rig)
    rig.run(22_000, ear=None)  # no face from just after the confirmation until +22 s
    assert len(rig.push.sent) == 1 and rig.orch.snapshot()["event"]["pc_alert"] is False
    rig.close_eyes(1_000)  # evidence needs 0.8 s of valid closure again
    alerts = rig.alerts(eid)
    assert len(rig.push.sent) == 1
    assert rig.orch.snapshot()["event"]["pc_alert"] is True
    assert "mobile_2" not in alerts or alerts["mobile_2"]["provider_status"] != "200"


def test_t19_pc_alert_does_not_depend_on_the_mobile_request(rig):
    rig.push.next_result = PushResult(False, "network")
    rig.start()
    eid = confirm(rig)
    rig.push.next_result = PushResult(False, "timeout")
    rig.close_eyes(20_100)
    snap = rig.orch.snapshot()
    assert snap["event"]["pc_alert"] is True
    assert snap["event"]["stages"]["mobile_1"] == "request_failed"
    assert rig.alerts(eid)["mobile_1"]["provider_status"] == "network"
    assert "push_request_failed" in [e["code"] for e in snap["errors"]]


def test_push_auth_and_missing_key_are_distinct_errors(rig):
    rig.push.next_result = PushResult(False, "400", auth_error=True)
    rig.start()
    eid = confirm(rig)
    assert [e["code"] for e in rig.orch.snapshot()["errors"]] == ["push_auth"]
    rig.orch.ack(eid, "awake", "c1")
    rig.orch.set_secret("pushover_app_token", "a" * 30)  # fixing the key clears the error
    assert rig.orch.snapshot()["errors"] == []


# ----------------------------------------------------------------------------- reaction
def test_t20_direct_and_estimated_confirmation_are_stored_apart(rig):
    rig.start()
    eid = confirm(rig)
    rig.close_eyes(2_000)
    rig.orch.ack(eid, "awake", "cmd-a")
    rig.run(61_000)
    eid2 = confirm(rig, pre_ms=0)
    rig.run(2_950)
    assert rig.phase == "ALERTING"  # 3 s of stable frontal open eyes not reached yet
    rig.run(150)
    assert rig.phase == "MONITORING"
    reactions = {e["eid"]: e["reaction"] for e in rig.events()}
    assert reactions == {eid: "direct", eid2: "estimated"}


def test_t20_half_open_or_hidden_eyes_do_not_confirm_but_the_teacher_direction_does(rig):
    rig.start()
    confirm(rig)
    rig.run(5_000, ear=0.30 * 0.45)  # neither closed nor clearly open
    assert rig.phase == "ALERTING"
    rig.run(5_000, turned=True)  # turned far away: nothing to judge
    snap = rig.orch.snapshot()
    assert snap["phase"] == "ALERTING" and snap["detection"] == {"level": "normal", "face": "ok", "hold": "turned"}
    rig.run(3_100, pitch=-14.5, yaw=12.0)  # looking over the laptop at the teacher, eyes open
    assert rig.phase == "MONITORING" and rig.events()[0]["reaction"] == "estimated"


def test_looking_down_and_typing_are_shown_as_held_judgement_not_drowsiness(rig):
    rig.start()
    rig.run(3_000)
    rig.run(10_000, ear=0.018, pitch=16.8)  # eyes on the keyboard / desk
    snap = rig.orch.snapshot()
    assert snap["phase"] == "MONITORING" and snap["detection"]["hold"] == "looking_down"
    rig.run(1_000)
    rig.run(10_000, ear=0.018, pitch=2.0, idle=300)  # typing with lowered eyes
    snap = rig.orch.snapshot()
    assert snap["phase"] == "MONITORING" and snap["detection"]["hold"] == "typing"
    assert rig.events() == [] and rig.push.sent == []
    rig.run(500, idle=10_000)
    assert rig.orch.snapshot()["detection"]["hold"] is None


def test_head_down_for_a_minute_opens_an_event_and_false_alarm_mutes_it(rig):
    rig.start()
    rig.run(3_000, idle=60_000)
    rig.run(59_000, ear=0.018, pitch=16.8, step=100)
    assert rig.phase == "MONITORING" and rig.events() == []  # 30 s used to be enough (DEC-054)
    rig.run(2_000, ear=0.018, pitch=16.8, step=100)
    assert rig.phase == "ALERTING" and rig.orch.event.reason == "head_down"
    eid = rig.orch.event.eid
    rig.run(10_200, ear=0.018, pitch=16.8, step=100)  # still head down: the alert escalates
    assert len(rig.push.sent) == 2
    rig.orch.ack(eid, "false_alarm", "c-reading")
    rig.run(5 * 60_000, ear=0.018, pitch=16.8, step=200)  # keeps reading for five minutes
    assert len(rig.events()) == 1 and rig.phase == "MONITORING"


def test_typing_during_an_alert_closes_it_as_estimated_awake(rig):
    rig.start()
    eid = confirm(rig)
    rig.run(3_200, ear=0.018, pitch=16.8, idle=200)  # woke up and is typing, eyes on the keyboard
    assert rig.phase == "MONITORING"
    assert {e["eid"]: e["reaction"] for e in rig.events()} == {eid: "estimated"}


def test_input_time_is_ignored_for_simulated_inputs(rig):
    rig.orch.sim_inputs = True  # dev build with the virtual camera: the PC's real input must not interfere
    rig.idle_ms = 100
    rig.start()
    rig.run(3_000)
    rig.close_eyes(DOZE_MS)
    assert rig.phase == "ALERTING"


def test_t20_false_alarm_keeps_the_recording_and_is_not_a_dozed_range(rig):
    rig.start()
    eid = confirm(rig)
    rig.close_eyes(1_000)
    rig.orch.ack(eid, "false_alarm", "cmd-f")
    rig.run(1_000)
    assert rig.events()[0]["reaction"] == "false_alarm"
    sid = rig.orch.session.sid
    rig.stop()
    assert views.note_detail(rig.db, sid)["dozed"] == []
    assert rig.clip(sid)["samples"] == (3_000 + DOZE_MS + 1_000 + 1_000) * 16  # the lecture itself is all there


def test_t20_ack_is_idempotent_and_scoped_to_the_session(rig):
    rig.start()
    eid = confirm(rig)
    rig.orch.ack(eid, "awake", "same-command")
    again = rig.orch.ack(eid, "false_alarm", "same-command")  # duplicate id: earlier result stands
    assert rig.events()[0]["reaction"] == "direct" and again["event"] is None
    with pytest.raises(ApiError) as e:
        rig.orch.ack("0" * 32, "awake", "other")
    assert e.value.status == 404
    with pytest.raises(ApiError) as e:
        rig.orch.ack(eid, "maybe", "x")
    assert e.value.status == 422
    rig.orch.session_action(None, "stop")
    rig.start()
    with pytest.raises(ApiError) as e:
        rig.orch.ack(eid, "awake", "later")  # an event of another session
    assert e.value.status == 404


def test_t20_priority_confirmation_beats_timeout_at_the_same_time(rig):
    rig.start()
    eid = confirm(rig)
    detected = rig.orch.event.detected_ms
    rig.run(detected + 60_000 - rig.clock.now_ms() - 50, ear=EAR_CLOSED)
    rig.clock.advance(50)  # exactly +60 s: timeout is due but not processed yet
    rig.orch.ack(eid, "awake", "cmd-edge")
    rig.orch.tick()
    ev = rig.events()[0]
    assert ev["reaction"] == "direct" and rig.phase == "MONITORING"


def test_t20_priority_stop_beats_confirmation_and_estimation_beats_timeout(rig):
    rig.start()
    eid = confirm(rig)
    rig.orch.ack(eid, "stop", "cmd-stop")  # 중단: closes the alert and pauses
    assert rig.events()[0]["reaction"] == "interrupted" and rig.phase == "PAUSED"
    again = rig.orch.ack(eid, "awake", "cmd-late")
    assert rig.events()[0]["reaction"] == "interrupted" and again["phase"] == "PAUSED"


def test_t20_stable_eyes_beat_timeout_when_both_fall_on_the_same_frame(rig):
    rig.start()
    confirm(rig)
    detected = rig.orch.event.detected_ms
    rig.close_eyes(detected + 56_950 - rig.clock.now_ms())
    rig.run(3_050)  # first open frame at +57.0 s: the 3 s hold completes on the frame at exactly +60 s
    assert rig.clock.now_ms() - detected == 60_000
    assert rig.events()[0]["reaction"] == "estimated" and rig.phase == "MONITORING"


def test_t21_no_response_for_60s(rig):
    rig.start()
    rig.run(600_000, step=200)  # 10 minutes of lecture audio
    rig.close_eyes(DOZE_MS)
    eid = rig.orch.event.eid
    detected = rig.orch.event.detected_ms
    rig.close_eyes(detected + 59_950 - rig.clock.now_ms())
    assert rig.phase == "ALERTING"
    rig.close_eyes(100)
    snap = rig.orch.snapshot()
    assert snap["phase"] == "PAUSED" and snap["session"]["pause_reason"] == "no_response"
    assert snap["notice"]["code"] == "rest_recommended" and snap["event"] is None
    assert not rig.camera.is_open and not rig.mic.is_open  # capture released
    ev = rig.events()[0]
    assert ev["reaction"] is None and ev["closed_ms"] - ev["detected_ms"] == 60_000
    # Paused, not stopped: the recording up to here stays open for a resume, nothing is processed.
    clip = rig.clips()[0]
    assert clip["sealed"] == 0
    assert rig.orch.session.recorder.samples == rig.orch.session.rel(detected + 60_000) * 16  # up to the pause
    assert rig.jobs() == [] and rig.executor.calls == []
    pushes = len(rig.push.sent)
    assert pushes == 2
    # Until a manual resume: no events, no pushes.
    for _ in range(100):
        rig.clock.advance(100)
        from refocus.detection import Frame

        rig.orch.on_frame(Frame(t_ms=rig.clock.now_ms(), valid=True, ear=EAR_CLOSED, pitch_deg=0, yaw_deg=0))
        rig.orch.tick()
    assert len(rig.events()) == 1 and len(rig.push.sent) == pushes
    from refocus import views

    record = views.history_detail(rig.db, ev["sid"], None)["events"][0]
    assert record["awake_ms"] is None and record["eid"] == eid  # NULL, never 0


# ----------------------------------------------------------------------------- clips
def test_t24_the_whole_session_is_sealed_sample_exact_when_it_stops(rig):
    rig.start()  # 10:00:00
    rig.run(19 * 60_000 - 200, step=200)
    rig.run(150)
    rig.close_eyes(DOZE_MS)  # closure seen from 10:19:00 -> confirmed a minute later, at 10:20:00
    eid = rig.orch.event.eid
    rig.close_eyes(35_000)
    rig.orch.ack(eid, "awake", "cmd")  # 10:20:35
    rig.run(25_000, step=200)
    sid = rig.orch.session.sid
    assert rig.clip(sid)["sealed"] == 0 and rig.jobs() == []
    rig.stop()  # 10:21:00
    clip = rig.clip(sid)
    total = 21 * 60 * RATE
    assert clip["samples"] == total and clip["sealed"] == 1 and clip["partial"] == 0
    assert clip["start_ms"] == 0 and clip["gaps"] == "[]" and clip["bytes"] == 44 + total * 2
    data = rig.wav_samples(clip)
    assert data.size == total and np.array_equal(data[:5], counter_pcm(0, 5))
    assert int(data[-1]) == (total - 1) % 30000  # every sample from the first to the stop, none after it
    assert file_sha256(rig.paths.clips / clip["path"]) == clip["sha256"]
    assert [p.name for p in rig.paths.clips.iterdir()] == [clip["path"]]  # the .part is gone
    assert len(rig.jobs()) == 1
    # The dozed range sits where it happened: 10:19:00 ~ 10:20:35.
    (r,) = views.note_detail(rig.db, sid)["dozed"]
    assert (r["t0"], r["t1"]) == (19 * 60_000, 20 * 60_000 + 35_000)


def test_t23_two_dozes_are_two_marks_on_the_one_recording(rig):
    rig.start()
    first = confirm(rig)
    rig.orch.ack(first, "awake", "c1")
    rig.run(61_000, step=200)
    rig.close_eyes(DOZE_MS)
    second = rig.orch.event.eid
    rig.orch.ack(second, "awake", "c2")
    rig.run(600)
    assert len(list(rig.paths.clips.iterdir())) == 1  # one file for the session, whatever happens in it
    sid = rig.orch.session.sid
    rig.stop()
    assert len(rig.clips()) == 1 and len(rig.jobs()) == 1
    marks = views.note_detail(rig.db, sid)["dozed"]
    assert [m["eid"] for m in marks] == [first, second] and marks[0]["t1"] < marks[1]["t0"]


def test_t24_revoking_recording_removes_the_sessions_recording_at_once(rig):
    rig.start()
    eid = confirm(rig)
    rig.close_eyes(2_000)
    assert len(list(rig.paths.clips.iterdir())) == 1 and len(rig.clips()) == 1
    snap = rig.orch.update_consent(recording="denied")
    assert snap["devices"]["mic"]["reason"] == "no_consent" and not rig.mic.is_open
    assert snap["session"]["recorded_ms"] is None
    assert rig.clips() == [] and list(rig.paths.clips.iterdir()) == []  # now, not at the end of the session
    rig.orch.ack(eid, "awake", "c")
    rig.run(1_000)
    rig.stop()
    assert rig.clips() == [] and list(rig.paths.clips.iterdir()) == [] and rig.jobs() == []
    row = rig.db.one("SELECT * FROM consent WHERE permission = 'recording'")
    assert row["revoked_at"] is not None


def test_t24_permission_given_again_records_from_that_moment_only(rig):
    rig.start()
    rig.run(3_000)
    rig.orch.update_consent(recording="denied")
    rig.run(2_000)
    rig.orch.update_consent(recording="permitted")
    rig.begin_audio()
    rig.run(4_000)
    sid = rig.orch.session.sid
    rig.stop()
    clip = rig.clip(sid)
    assert clip["start_ms"] == 5_000 and clip["samples"] == 4_000 * 16
    assert np.array_equal(rig.wav_samples(clip), counter_pcm(0, 4_000 * 16))  # nothing from before the withdrawal
    assert len(list(rig.paths.clips.iterdir())) == 1


def test_t24_permission_but_no_sound_leaves_no_recording(rig):
    rig.orch.start_session("permitted", False)  # the microphone never delivers a sample
    rig.run(3_000, audio=False)
    rig.stop()
    assert rig.clips() == [] and list(rig.paths.clips.iterdir()) == [] and rig.jobs() == []


def test_t24_a_failed_write_stops_the_recording_keeps_what_was_written_and_detection_continues(rig, monkeypatch):
    rig.start()
    rig.run(3_000)

    def fail(pcm):
        raise OSError("disk error")

    monkeypatch.setattr(rig.orch.session.recorder, "push", fail)
    rig.run(1_000)
    snap = rig.orch.snapshot()
    assert "clip_write_failed" in [e["code"] for e in snap["errors"]]
    assert snap["devices"]["mic"]["reason"] == "write_failed" and not rig.mic.is_open
    eid = confirm(rig, pre_ms=1_000)  # the camera path is unaffected
    rig.orch.ack(eid, "awake", "c")
    sid = rig.orch.session.sid
    rig.stop()
    clip = rig.clip(sid)
    assert clip["sealed"] == 1 and clip["samples"] == 3_000 * 16  # what reached the disk is kept, and gets its note
    assert len(rig.jobs()) == 1


def test_t24_a_recording_that_cannot_be_sealed_is_reported_and_never_processed(rig, monkeypatch):
    import refocus.orchestrator as orch_mod

    def fail(part, final):
        raise OSError("disk error")

    monkeypatch.setattr(orch_mod, "seal_part", fail)
    rig.start()
    rig.run(3_000)
    snap = rig.stop()
    assert rig.orch.snapshot()["phase"] == "IDLE" and snap["session"] is None  # the session still ends
    assert "clip_write_failed" in [e["code"] for e in rig.orch.snapshot()["errors"]]
    assert rig.jobs() == [] and rig.clips()[0]["sealed"] == 0


def test_mic_loss_during_an_event_is_a_gap_and_detection_continues(rig):
    rig.start()
    eid = confirm(rig, pre_ms=10_000)
    rig.close_eyes(3_000)
    rig.orch.on_mic_lost()
    assert rig.orch.snapshot()["devices"]["mic"]["state"] == "error"
    rig.close_eyes(4_000, audio=False)
    assert rig.phase == "ALERTING"  # the camera path is unaffected
    rig.orch.on_audio_start(rig.clock.now_ms())  # restored: the same file continues
    rig.close_eyes(2_000)
    rig.orch.ack(eid, "awake", "c")
    rig.run(600)
    sid = rig.orch.session.sid
    rig.stop()
    clip = rig.clip(sid)
    gaps = json.loads(clip["gaps"])
    lost_at = 10_000 + DOZE_MS + 3_000
    assert len(gaps) == 1 and gaps[0]["duration_ms"] == 4_000 and gaps[0]["at_ms"] == lost_at
    assert clip["samples"] == (lost_at + 2_000 + 600) * 16  # no silence was inserted


def test_camera_loss_is_a_device_error_not_drowsiness(rig):
    rig.start()
    rig.close_eyes(1_500)
    rig.orch.on_camera_error("read_failed")
    snap = rig.orch.snapshot()
    assert snap["phase"] == "DEVICE_ERROR" and snap["devices"]["camera"]["state"] == "error"
    assert snap["session"]["ticking"] is False and rig.events() == []
    rig.clock.advance(30_000)
    rig.orch.tick()
    assert rig.events() == []
    snap = rig.orch.session_action(None, "resume")
    assert snap["phase"] == "MONITORING" and snap["errors"] == []


# ----------------------------------------------------------------------------- consent / privacy
def test_t32_detection_only_three_minutes_no_mic_no_pcm_no_transfer(rig):
    rig.start("unknown")
    rig.run(120_000, step=200)
    eid = confirm(rig, pre_ms=0)
    rig.run(3_200)
    rig.run(55_000, step=200)
    assert rig.mic.opens == 0
    assert rig.orch.session.recorder is None and rig.orch.snapshot()["session"]["recorded_ms"] is None
    assert list(rig.paths.clips.iterdir()) == [] and rig.clips() == []
    assert rig.jobs() == [] and rig.executor.calls == []
    assert rig.events()[0]["eid"] == eid and rig.push.sent  # alerts still work
    assert rig.db.scalar("SELECT COUNT(*) FROM consent") == 0


def test_t32_consents_are_independent_and_keys_are_masked(rig):
    snap = rig.start("permitted", external=False)
    assert snap["session"]["external_summary"] is False
    perms = [r["permission"] for r in rig.db.all("SELECT permission FROM consent")]
    assert perms == ["recording"]
    rig.orch.update_consent(external_summary=True)
    rig.orch.update_consent(external_summary=False)
    row = rig.db.one("SELECT * FROM consent WHERE permission = 'external_summary'")
    assert row["revoked_at"] is not None and rig.orch.session.recording == "permitted"
    view = rig.orch.set_secret("openai_api_key", "sk-test-abcdefghijklmnop1234")
    masked = view["masked"]["openai_api_key"]
    assert masked.endswith("1234") and "abcdefgh" not in masked
    dump = "\n".join(str(tuple(r)) for t in ("settings", "meta", "session", "consent") for r in rig.db.all(f"SELECT * FROM {t}"))
    assert "sk-test" not in dump  # the raw key is never stored in SQLite


def test_power_suspend_pauses_and_waits_for_a_manual_resume(rig):
    rig.start()
    rig.run(2_000)
    snap = rig.orch.power_suspend()
    assert snap["phase"] == "PAUSED" and snap["session"]["pause_reason"] == "sleep"
    assert snap["notice"]["code"] == "paused_by_sleep" and not rig.camera.is_open
    rig.clock.advance(3_600_000)
    rig.orch.tick()
    assert rig.phase == "PAUSED" and rig.camera.opens == 1  # waking up is not a resume request


def test_calibration_flow_saves_a_baseline_only_when_valid(rig):
    from refocus.detection import Frame

    rig.db.execute("DELETE FROM baseline")
    snap = rig.orch.calibration_prepare()
    assert snap["phase"] == "CALIBRATING" and snap["calibration"]["step"] == "position"
    with pytest.raises(ApiError):
        rig.orch.start_session("permitted", False)
    rig.orch.calibration_start()
    for i in range(400):
        rig.clock.advance(50)
        valid = (i % 5) != 4  # 320 of the 399 frames inside the 20 s window
        t = rig.clock.now_ms()
        rig.orch.on_frame(Frame(t_ms=t, valid=True, ear=0.28, pitch_deg=3.0, yaw_deg=1.0) if valid else Frame.invalid(t))
        rig.orch.tick()
    snap = rig.orch.snapshot()
    assert snap["phase"] == "IDLE" and not rig.camera.is_open
    last = snap["calibration"]["last_result"]
    assert last["ok"] is True and last["reason"] is None and last["valid_ratio"] == pytest.approx(320 / 399, abs=1e-4)
    assert snap["calibration"]["has_baseline"] is True
    row = rig.db.one("SELECT * FROM baseline")
    assert row["ear_open"] == pytest.approx(0.28) and row["pitch_deg"] == pytest.approx(3.0)


def test_settings_validation(rig):
    with pytest.raises(ApiError):
        rig.orch.update_settings({"buffer_min": 10})  # the ring buffer and its setting are gone (DEC-048)
    with pytest.raises(ApiError):
        rig.orch.update_settings({"retention_days": 2})
    with pytest.raises(ApiError):
        rig.orch.update_settings({"unknown": 1})
    rig.start()
    rig.orch.update_settings({"sensitivity": "high"})
    assert rig.orch.detector.sensitivity == "high"
    assert "buffer_min" not in rig.orch.get_settings()
    assert rig.orch.get_settings()["prevent_sleep"] is False
