"""Unit — detection rules. T-10, T-11, T-12, T-13."""

from __future__ import annotations

import pytest

from refocus import config
from refocus.detection import EYE_NARROW, EYE_SHUT, EYE_USUAL, EYE_WIDE, Baseline, Calibrator, Detector, Frame, eye_aspect_ratio

BASE = Baseline(ear_open=0.30, pitch_deg=0.0, yaw_deg=0.0)
OPEN, CLOSED = 0.30, 0.06


def frame(t: int, ear: float | None = OPEN, pitch: float = 0.0, yaw: float = 0.0) -> Frame:
    if ear is None:
        return Frame.invalid(t)
    return Frame(t_ms=t, valid=True, ear=ear, pitch_deg=pitch, yaw_deg=yaw)


class Feeder:
    def __init__(self, detector: Detector, t: int = 0) -> None:
        self.d = detector
        self.t = t
        self.confirmed: list[tuple[int, str]] = []
        self.away = 0
        self.last = None

    def run(self, ms: int, ear: float | None = OPEN, pitch: float = 0.0, step: int = 10):
        for _ in range(ms // step):
            self.t += step
            self.last = self.d.feed(frame(self.t, ear, pitch))
            if self.last.confirmed:
                self.confirmed.append((self.t, self.last.confirmed))
            self.away += int(self.last.away_notice)
        return self.last


def test_ear_formula_and_zero_width():
    assert eye_aspect_ratio(10.0, 3.0, 5.0) == pytest.approx(0.4)  # (v1 + v2) / 2w
    assert eye_aspect_ratio(0.0, 3.0, 5.0) is None


def test_t11_blink_of_200ms_is_ignored():
    f = Feeder(Detector(BASE))
    f.run(1000)
    out = f.run(200, CLOSED)
    assert out.level == "normal" and not f.confirmed
    f.run(1000)
    assert f.d.level == "normal" and not f.confirmed


def test_t11_boundaries_790_800_1990_2000():
    f = Feeder(Detector(BASE))
    f.run(500)
    t0 = f.t + 10  # the first closed frame starts the timer
    levels: dict[int, str] = {}
    confirmed_at = None
    for _ in range(210):
        out = f.run(10, CLOSED)
        levels[f.t - t0] = out.level
        if out.confirmed and confirmed_at is None:
            confirmed_at = f.t - t0
    assert levels[790] == "normal"
    assert levels[800] == "suspect"
    assert levels[1990] == "suspect"
    assert confirmed_at == 2000
    assert f.confirmed == [(t0 + 2000, "eye_closure")]


@pytest.mark.parametrize("sensitivity,threshold", [("low", 0.30), ("standard", 0.35), ("high", 0.42)])
def test_t11_sensitivity_thresholds(sensitivity, threshold):
    below = Feeder(Detector(BASE, sensitivity))
    below.run(300)
    below.run(2100, OPEN * (threshold - 0.01))
    assert below.confirmed and below.confirmed[0][1] == "eye_closure"
    at = Feeder(Detector(BASE, sensitivity))
    at.run(300)
    at.run(2100, OPEN * threshold + 1e-9)  # r == threshold is not "below"
    assert not at.confirmed



def test_t11_a_closure_ends_when_the_lids_stay_open_no_sticky_state():
    f = Feeder(Detector(BASE))
    f.run(300)
    f.run(1000, CLOSED)
    assert f.d.level == "suspect"
    f.run(900, OPEN * 0.45)  # not closed, not wide open: the closure is over after 150 ms
    assert f.d.level == "normal"
    f.run(900, CLOSED)
    assert not f.confirmed, "two separate 1 s closures are not one 2 s closure"
    g = Feeder(Detector(BASE))
    g.run(300)
    g.run(1000, CLOSED)
    g.run(100, OPEN * 0.45)  # a flicker shorter than 150 ms does not break it
    g.run(1000, CLOSED)
    assert g.confirmed and g.confirmed[0][1] == "eye_closure"


def test_t11_working_gaze_with_blinks_never_confirms():
    """Measured on a real face (D-23): calibrated open EAR 0.303, but 0.229 (r = 0.75) while
    reading the screen, with blinks down to 0.02. The v1.1 values (closed < 0.60, reopen at
    0.80) kept every blink "closed" and confirmed within seconds."""
    measured = Baseline(ear_open=0.3034, pitch_deg=4.9, yaw_deg=-0.2)
    f = Feeder(Detector(measured))
    suspects = 0
    for second in range(120):
        f.run(840, 0.229, pitch=-0.6, step=60)
        f.run(180, 0.02, pitch=-0.6, step=60)  # a blink
        suspects += f.d.level == "suspect"
    f.run(5000, 0.191, pitch=-0.6, step=60)  # the lowest 10 % of the working gaze
    assert f.confirmed == [] and suspects == 0
    f.run(2100, 0.014, pitch=0.1, step=60)  # eyes really closed, facing the screen
    assert [reason for _, reason in f.confirmed] == ["eye_closure"]


def test_t11_invalid_frames_break_the_continuous_timer():
    f = Feeder(Detector(BASE))
    f.run(300)
    f.run(1500, CLOSED)
    f.run(100, None)  # unobservable: never interpolated as closed
    f.run(1500, CLOSED)
    assert not f.confirmed
    f.run(600, CLOSED)
    assert len(f.confirmed) == 1


def test_t11_frame_gap_over_250ms_resets():
    d = Detector(BASE)
    t = 0
    for _ in range(30):
        t += 50
        d.feed(frame(t, CLOSED))  # 1.5 s closed
    t += 260  # gap > 250 ms: the stretch was not observed
    out = d.feed(frame(t, CLOSED))
    assert out.level == "normal"
    for _ in range(30):
        t += 50
        out = d.feed(frame(t, CLOSED))
    assert not out.confirmed and out.level == "suspect"



def _nod_cycle(f: Feeder, closures: int, drop_deg: float, pause_ms: int = 400) -> None:
    """Nodding off: the eyes close with the head up, the head sinks, then jerks back."""
    f.run(500)
    for _ in range(closures):
        f.run(900, CLOSED, pitch=0.0)
        f.run(300, CLOSED, pitch=drop_deg)
        f.run(pause_ms, OPEN, pitch=0.0)


def test_t12_writing_fixture_never_confirms():
    f = Feeder(Detector(BASE))
    f.run(500)
    for _ in range(10):  # head down 30 deg with open eyes, repeatedly
        f.run(3000, OPEN, pitch=30.0)
        f.run(500, OPEN, pitch=0.0)
    assert f.confirmed == []


@pytest.mark.parametrize(
    "closures,drop,expect",
    [(3, 15.0, True), (3, 14.9, False), (2, 15.0, False), (2, 14.9, False), (3, 30.0, True)],
)
def test_t12_needs_both_three_closures_and_a_returned_drop(closures, drop, expect):
    f = Feeder(Detector(BASE))
    _nod_cycle(f, closures, drop)
    assert bool(f.confirmed) is expect
    if expect:
        assert f.confirmed[0][1] == "nod_pattern"



def test_t12_closures_outside_10s_window_do_not_count():
    f = Feeder(Detector(BASE))
    _nod_cycle(f, 3, 20.0, pause_ms=5000)  # too far apart: never 3 within 10 s
    assert f.confirmed == []



def test_t12_closure_counts_again_only_after_eyes_opened():
    f = Feeder(Detector(BASE))
    f.run(500)
    f.run(900, CLOSED)
    for _ in range(3):  # broken by lost frames, but the eyes never opened in between
        f.run(100, None)
        f.run(900, CLOSED)
    f.run(400, OPEN, pitch=20.0)  # one head drop with open eyes …
    f.run(300, OPEN)  # … and back up
    assert f.confirmed == []


def test_t12_copying_notes_from_the_board_never_confirms():
    """Looking down hides the eyes from a camera above the screen: measured EAR 0.018 with
    open eyes on the keyboard vs 0.014 with closed eyes (D-24). Repeated look-down / look-up
    must not be read as "3 closures + nod"."""
    f = Feeder(Detector(BASE))
    f.run(2000)
    held = 0
    for _ in range(15):
        f.run(2500, 0.018, pitch=16.8)  # writing: head down, lids hidden
        held += f.d.hold == "looking_down"
        f.run(2000, OPEN, pitch=0.0)  # looking up at the board
    assert f.confirmed == [] and held == 15


def test_t13_no_face_16s_one_away_notice_no_confirmation():
    f = Feeder(Detector(BASE))
    f.run(1000)
    states = {}
    for second in range(1, 17):
        out = f.run(1000, None, step=50)
        states[second] = out.face
    assert states[1] == "ok" and states[2] == "unrecognized"
    assert states[14] == "unrecognized" and states[15] == "away"
    assert f.away == 1
    assert f.confirmed == []
    out = f.run(100)
    assert out.face == "ok"


def test_t13_stalled_camera_is_unobserved_time_not_closure():
    d = Detector(BASE)
    t = 0
    for _ in range(20):
        t += 50
        d.feed(frame(t, CLOSED))
    out = d.tick(t + 2500)  # no frames at all for 2.5 s
    assert out.face == "unrecognized" and out.level == "normal" and not out.confirmed


def test_cooldown_blocks_reconfirmation_for_60s():
    f = Feeder(Detector(BASE))
    f.run(300)
    f.run(2010, CLOSED)  # the timer starts at the first closed frame
    assert len(f.confirmed) == 1
    f.d.open_event()
    f.run(1000, CLOSED)
    f.d.close_event(f.t)
    closed_at = f.t
    f.run(59_000, CLOSED, step=50)
    assert len(f.confirmed) == 1
    f.run(2000, CLOSED, step=50)
    assert len(f.confirmed) == 2 and f.confirmed[1][0] >= closed_at + config.COOLDOWN_MS



def _awake_times(steps) -> list[int]:
    d = Detector(BASE)
    d.open_event()
    t, fired = 0, []
    for ms, kw in steps:
        for _ in range(ms // 10):
            t += 10
            f = Frame.invalid(t, "turned") if kw.get("turned") else frame(t, kw.get("ear", OPEN), kw.get("pitch", 0.0), kw.get("yaw", 0.0))
            if kw.get("idle") is not None:
                f = Frame(t_ms=t, valid=f.valid, invalid_reason=f.invalid_reason, ear=f.ear, pitch_deg=f.pitch_deg, yaw_deg=f.yaw_deg, input_idle_ms=kw["idle"])
            if d.feed(f).awake_estimated:
                fired.append(t)
    return fired


def test_awake_hold_needs_3s_of_clearly_open_eyes_and_tolerates_a_blink():
    assert _awake_times([(2000, {}), (150, {"ear": CLOSED}), (840, {})]) == []  # 2.99 s
    assert len(_awake_times([(2000, {}), (150, {"ear": CLOSED}), (860, {})])) == 1  # a blink does not restart it
    # A dip longer than a blink restarts the hold.
    assert _awake_times([(2500, {}), (400, {"ear": CLOSED}), (2900, {})]) == []
    assert len(_awake_times([(2500, {}), (400, {"ear": CLOSED}), (3100, {})])) == 1
    # Half-open eyes (between "closed" and "clearly open") are not a confirmation.
    assert _awake_times([(6000, {"ear": OPEN * 0.45})]) == []


def test_awake_is_recognised_toward_the_teacher_but_not_where_the_eyes_are_hidden():
    # Looking over the laptop at the teacher: head raised 14 deg, a little to the side.
    assert len(_awake_times([(3100, {"pitch": -14.5, "yaw": 12.0})])) == 1
    # Head down with hidden lids, or turned far away: nothing to confirm from.
    assert _awake_times([(6000, {"ear": 0.018, "pitch": 16.8})]) == []
    assert _awake_times([(6000, {"turned": True})]) == []


def test_typing_for_3s_during_an_alert_counts_as_awake():
    assert _awake_times([(2900, {"ear": 0.018, "pitch": 16.8, "idle": 200})]) == []
    assert len(_awake_times([(3100, {"ear": 0.018, "pitch": 16.8, "idle": 200})])) == 1
    assert _awake_times([(6000, {"ear": 0.018, "pitch": 16.8, "idle": 1500})]) == []  # one old key press is not activity


def _calibration(valid: int, total: int = 100) -> Calibrator:
    c = Calibrator(0)
    step = 20_000 // total
    for i in range(total):
        t = i * step
        c.feed(frame(t, OPEN if i < valid else None))
    return c


def test_t10_valid_ratio_79_rejected_80_accepted():
    rejected = _calibration(79).result()
    assert not rejected.ok and rejected.reason == "low_valid" and rejected.valid_ratio == pytest.approx(0.79)
    accepted = _calibration(80).result()
    assert accepted.ok and accepted.valid_ratio == pytest.approx(0.80)
    assert accepted.baseline.ear_open == pytest.approx(OPEN)


def test_t10_baseline_is_median_of_the_open_phase_only():
    c = Calibrator(0)
    for i in range(400):
        t = i * 50
        blinking = t >= config.CALIB_OPEN_MS and (i % 20) < 3
        c.feed(Frame(t_ms=t, valid=True, ear=0.05 if blinking else 0.32, pitch_deg=4.0, yaw_deg=-2.0))
    r = c.result()
    assert r.ok
    assert r.baseline.ear_open == pytest.approx(0.32)
    assert r.baseline.pitch_deg == pytest.approx(4.0) and r.baseline.yaw_deg == pytest.approx(-2.0)
    assert c.step(0) == "open_eyes" and c.step(15_000) == "blink" and c.done(20_000)


# ----------------------------------------------------------------------------- lids that cannot be observed (D-24, D-25)
KEYBOARD = dict(ear=0.018, pitch=16.8)  # measured: looking at the keyboard with open eyes


class Timeline:
    def __init__(self, sensitivity: str = "standard") -> None:
        self.d = Detector(BASE, sensitivity)
        self.t = 0
        self.confirmed: list[tuple[int, str]] = []
        self.holds: set = set()
        self.away = 0
        self.faces: set = set()

    def run(self, ms: int, ear: float | None = OPEN, pitch: float = 0.0, idle: int | None = None, turned: bool = False, step: int = 50):
        out = None
        for _ in range(ms // step):
            self.t += step
            if turned:
                f = Frame.invalid(self.t, "turned")
            elif ear is None:
                f = Frame.invalid(self.t)
            else:
                f = Frame(t_ms=self.t, valid=True, ear=ear, pitch_deg=pitch, yaw_deg=0.0, input_idle_ms=idle)
            out = self.d.feed(f)
            if out.confirmed:
                self.confirmed.append((self.t, out.confirmed))
            self.holds.add(out.hold)
            self.faces.add(out.face)
            self.away += int(out.away_notice)
        return out


def test_looking_down_is_held_and_only_a_long_stretch_confirms():
    tl = Timeline()
    tl.run(3000)
    start = tl.t
    out = tl.run(29_000, **KEYBOARD)
    assert tl.confirmed == [] and out.hold == "looking_down" and out.level == "normal"
    tl.run(1500, **KEYBOARD)
    assert [(t - start) // 1000 for t, _ in tl.confirmed] == [30]
    assert tl.confirmed[0][1] == "head_down"


@pytest.mark.parametrize("sensitivity,seconds", [("low", 60), ("standard", 30), ("high", 15)])
def test_head_down_wait_follows_sensitivity(sensitivity, seconds):
    tl = Timeline(sensitivity)
    tl.run(3000)
    tl.run(seconds * 1000 - 1000, **KEYBOARD)
    assert tl.confirmed == []
    tl.run(1500, **KEYBOARD)
    assert [reason for _, reason in tl.confirmed] == ["head_down"]


def test_looking_up_or_touching_the_keyboard_restarts_the_head_down_wait():
    tl = Timeline()
    tl.run(3000)
    for _ in range(6):  # 2.5 minutes of writing with a glance up every 25 s
        tl.run(25_000, **KEYBOARD)
        tl.run(600)
    assert tl.confirmed == []
    for _ in range(6):  # looking at the keyboard, a key press every 20 s
        tl.run(20_000, **KEYBOARD)
        tl.run(200, **KEYBOARD, idle=50)
    assert tl.confirmed == []


def test_a_short_loss_of_the_face_does_not_restart_the_head_down_wait():
    tl = Timeline()
    tl.run(3000)
    for _ in range(31):  # measured: the face drops out for a moment at steep angles
        tl.run(900, **KEYBOARD)
        tl.run(100, None)
    assert [reason for _, reason in tl.confirmed] == ["head_down"]


def test_noisy_lid_values_while_head_down_do_not_restart_the_wait():
    """Measured with the head dropped and eyes closed: EAR 0.012 .. 0.082 — sometimes above
    the "closed" threshold of a user with a small open-eye baseline."""
    small = Baseline(ear_open=0.229, pitch_deg=0.0, yaw_deg=0.0)  # closed below 0.080
    d = Detector(small)
    t, confirmed = 0, []
    for _ in range(60):
        t += 50
        d.feed(Frame(t_ms=t, valid=True, ear=0.229, pitch_deg=0.0, yaw_deg=0.0))
    start = t
    for i in range(640):  # 32 s
        t += 50
        ear = 0.085 if i % 7 in (0, 1, 2, 3) else 0.03  # 200 ms above the threshold, again and again
        out = d.feed(Frame(t_ms=t, valid=True, ear=ear, pitch_deg=22.7, yaw_deg=0.0))
        if out.confirmed:
            confirmed.append(((t - start) // 1000, out.confirmed))
    assert confirmed == [(30, "head_down")]


def test_typing_means_working_not_dozing():
    tl = Timeline()
    tl.run(3000)
    out = tl.run(20_000, ear=0.018, pitch=2.0, idle=400)  # eyes on the keyboard, head barely moved
    assert tl.confirmed == [] and out.hold == "typing" and out.level == "normal"
    tl.run(1900, ear=0.018, pitch=2.0, idle=3500)  # hands still for 3.5 s: now it is counted
    assert tl.confirmed == []
    tl.run(200, ear=0.018, pitch=2.0, idle=5500)
    assert [reason for _, reason in tl.confirmed] == ["eye_closure"]


def test_eyes_closed_first_then_the_head_sinks_is_confirmed_on_time():
    tl = Timeline()
    tl.run(3000)
    start = tl.t + 50
    tl.run(900, CLOSED, pitch=0.0)  # 0.9 s closed with the head up
    tl.run(1200, CLOSED, pitch=22.7)  # then the head drops (measured dozing posture)
    assert [(t - start, reason) for t, reason in tl.confirmed] == [(2000, "eye_closure")]


def test_head_going_down_together_with_the_eyes_is_a_look_down():
    tl = Timeline()
    tl.run(3000)
    tl.run(400, 0.018, pitch=3.0)  # the eyes lead …
    out = tl.run(10_000, 0.018, pitch=16.8)  # … the head follows within half a second
    assert tl.confirmed == [] and out.hold == "looking_down"


def test_a_turned_face_is_not_judged_and_not_absent():
    tl = Timeline()
    tl.run(2000)
    tl.run(1500, CLOSED)  # a closure in progress …
    out = tl.run(20_000, turned=True)  # … then looking at a teacher at the side for 20 s
    assert out.hold == "turned" and out.face == "ok" and out.level == "normal"
    assert tl.confirmed == [] and tl.away == 0 and tl.faces == {"ok"}
    out = tl.run(100)
    assert out.hold is None


def test_watching_the_teacher_does_not_make_the_screen_pose_look_lowered():
    tl = Timeline()
    tl.run(2000)
    tl.run(90_000, OPEN, pitch=-14.5)  # 90 s looking up at the teacher
    start = tl.t + 50
    tl.run(2100, CLOSED, pitch=0.0)  # back at the screen and the eyes close at once
    assert [(t - start, reason) for t, reason in tl.confirmed] == [(2000, "eye_closure")]


def test_the_open_eye_pose_follows_a_change_of_posture():
    tl = Timeline()
    tl.run(2000)
    out = tl.run(200, CLOSED, pitch=11.0)
    assert out.hold == "looking_down"  # 11 deg below the calibrated pose
    tl.run(30_000, OPEN, pitch=10.0)  # the user now sits lower, eyes visibly open
    start = tl.t + 50
    out = tl.run(2100, CLOSED, pitch=11.0)
    assert out.hold is None and [(t - start, r) for t, r in tl.confirmed] == [(2000, "eye_closure")]


# ----------------------------------------------------------------------------- where the camera sits (DEC-044)
def test_a_stale_calibration_pose_does_not_pin_the_reference():
    """Recorded on a real face (PROGRESS, 2026-12-09): the stored calibration had pitch +4.9
    while the same user looked at the screen at -6.5. With the reference floored at
    calibration - 6 = -1.1, it sat 5.4 deg below the real screen pose, so a look at the desk
    that lowered the head by 8 .. 13 deg was counted as closed eyes and confirmed after 2 s.
    The desk pitch used here (+4.0) is illustrative, not a measurement."""
    tl = Timeline()
    tl.d = Detector(Baseline(ear_open=0.303, pitch_deg=4.9, yaw_deg=0.0))
    tl.run(30_000, 0.229, pitch=-6.5)  # measured: looking at the screen, r = 0.76
    assert tl.d.pose_ref == pytest.approx(-6.5)
    out = tl.run(10_000, 0.018, pitch=4.0)  # looking at the desk: 10.5 deg below the screen pose
    assert out.hold == "looking_down" and tl.confirmed == []


@pytest.mark.parametrize("camera_offset", [-20.0, 0.0, 15.0])
def test_judgement_does_not_depend_on_where_the_camera_sits(camera_offset):
    """A laptop on a stand, on the desk, or a camera mounted higher shifts every absolute
    angle. Only differences inside the session count — whatever the stored calibration says."""
    tl = Timeline()  # BASE was calibrated at pitch 0: wrong for every offset but 0
    tl.run(10_000, OPEN, pitch=camera_offset)
    out = tl.run(5_000, 0.018, pitch=camera_offset + 10.0)  # 10 deg down: the desk
    assert out.hold == "looking_down" and tl.confirmed == []
    tl.run(3_000, OPEN, pitch=camera_offset)
    start = tl.t + 50
    tl.run(2_100, CLOSED, pitch=camera_offset)  # eyes closed at the screen pose
    assert [(t - start, reason) for t, reason in tl.confirmed] == [(2000, "eye_closure")]


def test_the_remembered_screen_pose_expires_after_ten_minutes():
    tl = Timeline()
    tl.run(10_000)  # the screen pose
    tl.run(2 * 60_000, OPEN, pitch=-9.0)  # sitting up straighter: 9 deg more raised
    out = tl.run(300, 0.018, pitch=0.0)
    assert out.hold is None  # 2 min on, the old screen pose is still remembered: counted
    tl.run(11 * 60_000, OPEN, pitch=-9.0)
    out = tl.run(300, 0.018, pitch=0.0)
    assert out.hold == "looking_down"  # now -9 is the working pose, and 0 is 9 deg below it


def test_false_alarm_on_a_head_down_alert_mutes_that_path_for_ten_minutes():
    tl = Timeline()
    tl.run(3000)
    tl.run(31_000, **KEYBOARD)
    assert [reason for _, reason in tl.confirmed] == ["head_down"]
    tl.d.open_event()
    muted_at = tl.t
    tl.d.close_event(tl.t, reason="head_down", false_alarm=True)  # "I was reading"
    tl.run(9 * 60_000, **KEYBOARD, step=200)
    assert len(tl.confirmed) == 1
    tl.run(2100, CLOSED, pitch=0.0)  # the visible-eye path still works meanwhile
    assert [reason for _, reason in tl.confirmed] == ["head_down", "eye_closure"]
    tl.d.open_event()
    tl.d.close_event(tl.t, reason="eye_closure", false_alarm=False)
    tl.run(1000)
    tl.run(2 * 60_000, **KEYBOARD, step=200)  # the mute runs out during this stretch
    when, reason = tl.confirmed[2]
    assert reason == "head_down" and when >= muted_at + 10 * 60_000


def test_head_down_persisting_is_evidence_while_an_alert_is_open():
    tl = Timeline()
    tl.run(3000)
    out = tl.run(5000, **KEYBOARD)
    assert out.drowsy_evidence is False  # no alert open: just "looking down"
    tl.d.open_event()
    out = tl.run(2000, **KEYBOARD)
    assert out.drowsy_evidence is True
    out = tl.run(500)
    assert out.drowsy_evidence is False


# ----------------------------------------------------------------------------- lids per frame (DEC-047)
def test_lids_are_reported_frame_by_frame_with_no_delay():
    d = Detector(BASE)
    assert d.feed(frame(100)).lids == "open"
    assert d.feed(frame(170, CLOSED)).lids == "closed"  # the first closed frame, not after 200 ms
    assert d.feed(frame(240, CLOSED)).lids == "closed"
    assert d.feed(frame(310)).lids == "open"  # and open again on the first open frame


def test_lids_follow_the_sensitivity_boundary():
    half = 0.30 * 0.38  # r = 0.38: closed for "high" (0.42), open for "standard" (0.35)
    assert Detector(BASE, "high").feed(frame(100, half)).lids == "closed"
    assert Detector(BASE, "standard").feed(frame(100, half)).lids == "open"


def test_lids_are_unknown_when_they_were_not_observed():
    d = Detector(BASE)
    d.feed(frame(100))
    assert d.feed(frame(170, None)).lids is None  # no face
    assert d.feed(Frame.invalid(240, "turned")).lids is None  # turned away
    assert d.tick(600).lids is None  # no frame at all


def test_closed_looking_lids_are_not_reported_where_judgement_is_held():
    tl = Timeline()
    tl.run(3000)  # the open-eye pose settles at pitch 0
    # Head down toward the keyboard: the eye is hidden, open or not.
    assert tl.run(300, **KEYBOARD).lids is None
    assert tl.run(300, ear=OPEN, pitch=KEYBOARD["pitch"]).lids == "open"  # seen open is still open
    # Hands on the keyboard with lowered eyes and the head up.
    typing = Detector(BASE)
    typing.feed(frame(100))
    out = typing.feed(Frame(t_ms=170, valid=True, ear=CLOSED, pitch_deg=0.0, yaw_deg=0.0, input_idle_ms=500))
    assert out.lids is None and out.hold == "typing"
    out = typing.feed(Frame(t_ms=240, valid=True, ear=OPEN, pitch_deg=0.0, yaw_deg=0.0, input_idle_ms=500))
    assert out.lids == "open"


# ----------------------------------------------------------------------------- each eye by itself (DEC-049)
USUAL = 0.24  # how open the eyes are in these tests once the session has seen them: r = 0.8
BOTH_USUAL, BOTH_SHUT = (EYE_USUAL, EYE_USUAL), (EYE_SHUT, EYE_SHUT)


def two_eyes(t: int, left: float, right: float, pitch: float = 0.0, yaw: float = 0.0) -> Frame:
    return Frame(t_ms=t, valid=True, ear=(left + right) / 2, ear_left=left, ear_right=right, pitch_deg=pitch, yaw_deg=yaw)


def wink(t: int, left: float, right: float, pitch: float = 0.0, yaw: float = 0.0) -> Frame:
    """What the camera module hands over when one eye reads far smaller than the other."""
    return Frame(t_ms=t, valid=False, invalid_reason="occluded", ear_left=left, ear_right=right, pitch_deg=pitch, yaw_deg=yaw)


class Eyes:
    """A detector that has watched usual open eyes for three seconds, fed at 15 fps."""

    def __init__(self, sensitivity: str = "standard", warm: bool = True) -> None:
        self.d = Detector(BASE, sensitivity)
        self.t = 0
        if warm:
            self.see(3000, USUAL, USUAL)

    def see(self, ms: int, left: float, right: float, make=two_eyes, **kw):
        out = None
        for _ in range(max(1, ms // 67)):
            self.t += 67
            out = self.d.feed(make(self.t, left, right, **kw))
        return out


def test_each_eye_is_reported_by_itself():
    e = Eyes()
    assert e.see(200, USUAL, USUAL).eyes == BOTH_USUAL
    # Both shut: the frame the closure timer counts, and both eyes of the display.
    out = e.see(67, 0.02, 0.02)
    assert out.lids == "closed" and out.eyes == BOTH_SHUT
    # The left lid alone below the threshold while the mean is still above it.
    out = e.see(67, 0.08, 0.16)
    assert out.lids == "open" and out.eyes == (EYE_SHUT, EYE_USUAL)  # shut at once; the other eye's step takes two frames
    assert e.see(134, 0.08, 0.16).eyes == (EYE_SHUT, EYE_NARROW)


def test_shutting_is_immediate_and_one_noisy_frame_does_not_change_an_open_step():
    e = Eyes()
    assert e.see(67, USUAL, 0.31).eyes == BOTH_USUAL  # one frame that reads wide on the right
    assert e.see(67, USUAL, USUAL).eyes == BOTH_USUAL
    assert e.see(67, 0.02, 0.02).eyes == BOTH_SHUT  # the first shut frame, not the third
    assert e.see(67, USUAL, USUAL).eyes == BOTH_USUAL  # and open again at once


def test_wide_and_narrowed_are_measured_against_the_usual_opening_of_this_session():
    e = Eyes()
    assert e.see(300, USUAL * 1.25, USUAL * 1.25).eyes == (EYE_WIDE, EYE_WIDE)
    assert e.see(300, USUAL, USUAL).eyes == BOTH_USUAL
    assert e.see(300, USUAL * 0.6, USUAL * 0.6).eyes == (EYE_NARROW, EYE_NARROW)  # r = 0.48: not shut
    assert e.see(300, USUAL * 1.25, USUAL).eyes == (EYE_WIDE, EYE_USUAL)  # one eye alone
    # The same reading is "as usual" for someone whose eyes are usually that open.
    other = Eyes(warm=False)
    other.see(3000, USUAL * 1.25, USUAL * 1.25)
    assert other.see(300, USUAL * 1.25, USUAL * 1.25).eyes == BOTH_USUAL


def test_the_open_steps_do_not_flicker_at_their_limits():
    e = Eyes()
    assert e.see(300, USUAL * 1.21, USUAL).eyes == (EYE_WIDE, EYE_USUAL)
    assert e.see(300, USUAL * 1.15, USUAL).eyes == (EYE_WIDE, EYE_USUAL)  # still above 1.12
    assert e.see(300, USUAL * 1.10, USUAL).eyes == BOTH_USUAL
    assert e.see(300, USUAL * 1.15, USUAL).eyes == BOTH_USUAL  # and not wide again below 1.20
    assert e.see(300, USUAL, USUAL * 0.69).eyes == (EYE_USUAL, EYE_NARROW)
    assert e.see(300, USUAL, USUAL * 0.75).eyes == (EYE_USUAL, EYE_NARROW)  # still below 0.78
    assert e.see(300, USUAL, USUAL * 0.80).eyes == BOTH_USUAL


def test_nothing_is_called_wide_or_narrowed_before_the_session_has_seen_the_eyes():
    e = Eyes(warm=False)
    assert e.see(67, 0.40, 0.40).eyes == BOTH_USUAL  # far above the calibrated 0.30, but no comparison yet
    assert e.see(67, 0.14, 0.14).eyes == BOTH_USUAL
    assert e.see(67, 0.02, 0.02).eyes == BOTH_SHUT  # shut needs no comparison


def test_a_wink_is_drawn_although_the_judgement_does_not_count_the_frame():
    e = Eyes()
    out = e.see(67, 0.03, 0.26, make=wink)
    assert out.eyes == (EYE_SHUT, EYE_USUAL) and out.lids is None
    out = e.see(67, 0.26, 0.03, make=wink)
    assert out.eyes == (EYE_USUAL, EYE_SHUT)
    # Held for three seconds it is still no closure: nothing is suspected or confirmed.
    for _ in range(45):
        out = e.see(67, 0.03, 0.26, make=wink)
        assert out.level == "normal" and out.confirmed is None and not out.drowsy_evidence
    assert out.eyes == (EYE_SHUT, EYE_USUAL)


def test_one_small_eye_is_not_a_wink_when_the_face_is_turned_or_the_head_is_down():
    e = Eyes()
    assert e.see(67, 0.03, 0.26, make=wink, yaw=config.WINK_MAX_YAW_DEG).eyes == (EYE_SHUT, EYE_USUAL)
    assert e.see(67, 0.03, 0.26, make=wink, yaw=config.WINK_MAX_YAW_DEG + 1).eyes is None  # the far eye only looks smaller
    assert e.see(67, 0.03, 0.26, make=wink, yaw=-(config.WINK_MAX_YAW_DEG + 1)).eyes is None
    assert e.see(67, 0.03, 0.26, make=wink, pitch=config.HEAD_LOW_DEG).eyes is None  # lids hidden from the camera
    assert e.d.feed(Frame.invalid(e.t + 67, "occluded")).eyes is None  # a source that gives no readings per eye


def test_the_eyes_are_unknown_whenever_the_lids_are():
    e = Eyes()
    assert e.d.feed(Frame.invalid(e.t + 67)).eyes is None  # no face
    assert e.d.feed(Frame.invalid(e.t + 134, "turned")).eyes is None
    assert e.d.tick(e.t + 2000).eyes is None  # no frame at all
    tl = Timeline()
    tl.run(3000)
    assert tl.run(300, **KEYBOARD).eyes is None  # head down, closed-looking: judgement held, nothing drawn


def test_frames_with_the_head_down_do_not_teach_what_usual_is():
    e = Eyes()
    # Reading at the desk with the eyes open: they read smaller for as long as it lasts.
    e.see(20_000, USUAL * 0.6, USUAL * 0.6, pitch=16.8)
    # Had that been learned, the same reading with the head up would now be "as usual".
    assert e.see(300, USUAL * 0.6, USUAL * 0.6).eyes == (EYE_NARROW, EYE_NARROW)


def test_a_frame_without_readings_per_eye_has_two_equal_eyes():
    d = Detector(BASE)
    assert d.feed(frame(100)).eyes == BOTH_USUAL
    assert d.feed(frame(170, CLOSED)).eyes == BOTH_SHUT


def test_the_eye_steps_change_nothing_that_is_judged():
    """The same lecture seen with and without readings per eye gives the same judgement."""
    plain, split = Detector(BASE), Detector(BASE)
    t, seen = 0, []
    script = [(3000, OPEN), (2100, CLOSED), (1000, OPEN)]
    for ms, ear in script:
        for _ in range(ms // 50):
            t += 50
            a = plain.feed(frame(t, ear))
            b = split.feed(two_eyes(t, ear * 1.1, ear * 0.9))  # the same mean, unequal eyes
            assert (a.level, a.confirmed, a.lids, a.hold, a.r) == (b.level, b.confirmed, b.lids, b.hold, pytest.approx(b.r))
            seen.append(a.confirmed)
    assert "eye_closure" in seen
