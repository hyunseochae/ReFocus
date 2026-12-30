"""Drowsiness-sign detection — pure logic, no devices (FR-10..FR-14, FR-20).

Input is one `Frame` of features per processed camera frame. Nothing here knows about
images: the vision module extracts features and discards the frame.

Rules (SPEC 9.2 감지 상태 전이 및 신호 정의, re-tuned on a real face — DECISION D-23..D-26;
what is confirmed was changed at the user's request by DEC-054):
- r = mean EAR of both eyes / personal open-eye median.
- lid closed when r < threshold (0.30 / 0.35 / 0.42); clearly open at r >= 0.55. A closure
  ends when the lids stay non-closed for more than 150 ms (no sticky hysteresis).
- continuous *counted* closure 0.8 s -> suspect. Nothing is confirmed from that alone.
- a closed-looking lid is only counted where the lids can be observed:
    * not while the keyboard / mouse was used in the last 3 s (the user is working),
    * not while the head is >= 8 deg below the recent open-eye pose (looking at the desk or
      keyboard hides the eye from a camera above the screen) — unless the closure had
      already lasted 0.8 s before the head went down (eyes closed first, then the head sank).
  That pose is taken from what this session observes, not from the stored calibration:
  where the camera sits (laptop on a stand, on the desk, a camera mounted higher) changes
  every absolute angle, so only differences inside the current session are used (DEC-044).
- one thing is confirmed (DEC-054): the signs of sleep going on for a minute. A frame
  shows them when the eyes are not seen open — the lids are counted as closed, or the head
  is down with the lids hidden — and the hands are off the PC. Only observed time adds up.
  Typing or moving the mouse, eyes clearly open for more than 0.2 s, turning the head
  (> 40 deg, or 15 deg within 2 s) or 2 s without any such frame end the stretch, and the
  next one starts from zero. Shorter breaks (a lost face, a flicker) only pause it.
  The reason is "head_down" when most of the minute was head-down, else "eye_closure".
- invalid frames (no face, several faces, one eye hidden, eye width 0, low confidence,
  frame gap > 250 ms) reset the closure timer and are never read as "eyes closed". They do
  not count toward the minute either.
- a face turned > 40 deg is present but not judged: timers reset, not counted as absent.
- no valid face for 2 s -> unrecognized, 15 s -> "possibly away". Both only hold judgement.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from statistics import median
from typing import Iterable, Literal

from . import config

InvalidReason = Literal[
    "no_face", "multi_face", "low_confidence", "occluded", "eye_width_zero", "frame_gap", "turned"
]
Level = Literal["normal", "suspect"]
FaceState = Literal["ok", "unrecognized", "away"]
# What most of the confirmed minute looked like. "nod_pattern" is no longer produced
# (DEC-054); events recorded before that still carry it.
ConfirmReason = Literal["eye_closure", "head_down"]
Hold = Literal["typing", "looking_down", "turned"]
Lids = Literal["open", "closed"]
# How the expression LCD draws one eye (DEC-049). There is no step above "as usual": an eye
# opened wider than usual is drawn as usual (DEC-052).
EYE_SHUT, EYE_NARROW, EYE_USUAL = 0, 1, 2

# The open-eye pose never drifts further above (more raised than) the most lowered open-eye
# pose this session has seen in the last few minutes.
POSE_SLACK_DEG = 6.0
POSE_MIN_SAMPLES = 10


def eye_aspect_ratio(w: float, v1: float, v2: float) -> float | None:
    """EAR = (v1 + v2) / (2w). Returns None when the eye width is zero (invalid sample)."""
    if w <= 0:
        return None
    return (v1 + v2) / (2.0 * w)


@dataclass(frozen=True)
class Frame:
    """Features of one processed frame. `ear`/angles are raw (not baseline-relative)."""

    t_ms: int
    valid: bool
    invalid_reason: InvalidReason | None = None
    ear: float | None = None  # mean of both eyes
    # Each eye by itself, the user's own left and right. Only the expression LCD reads them
    # (DEC-049). They also travel with an "occluded" frame — one eye far smaller than the
    # other, which the judgement treats as hidden and which is also what a wink looks like.
    ear_left: float | None = None
    ear_right: float | None = None
    pitch_deg: float | None = None  # raw head pitch, positive = looking down
    yaw_deg: float | None = None  # raw head yaw
    # Milliseconds since the last keyboard / mouse input on this PC (None = unknown).
    # Only the elapsed time is used — never which keys or where the pointer is.
    input_idle_ms: int | None = None

    @staticmethod
    def invalid(t_ms: int, reason: InvalidReason = "no_face") -> "Frame":
        return Frame(t_ms=t_ms, valid=False, invalid_reason=reason)


@dataclass(frozen=True)
class Baseline:
    """Personal reference saved by calibration (FR-10)."""

    ear_open: float
    pitch_deg: float
    yaw_deg: float
    valid_ratio: float = 1.0

    def ratio(self, ear: float) -> float:
        return ear / self.ear_open if self.ear_open > 0 else 0.0


@dataclass
class DetectorOutput:
    """What changed while processing one frame or tick."""

    level: Level = "normal"
    face: FaceState = "ok"
    confirmed: ConfirmReason | None = None  # set exactly once per confirmation
    # With `confirmed`: when the stretch that was confirmed began (the first of its frames).
    onset_ms: int | None = None
    away_notice: bool = False  # set once when the 15 s mark is crossed
    awake_estimated: bool = False  # set once when the 3 s stable-open hold completes
    # Evidence used by the alert stager: a valid frame that still shows sustained closure.
    drowsy_evidence: bool = False
    # Why a closed-looking lid is currently not being counted (shown to the user).
    hold: Hold | None = None
    r: float | None = None
    pitch_down_deg: float | None = None  # relative to the recent open-eye pose
    # The lids as seen in this one frame, for the expression LCD to mirror (DEC-047). None
    # whenever they were not observed: no face, turned away, or a closed-looking lid in a
    # frame where judgement is held (head down, hands on the keyboard). Never a guess.
    lids: Lids | None = None
    # The same frame eye by eye, (the user's left, the user's right), each EYE_SHUT ..
    # EYE_USUAL (DEC-049, DEC-052). Set whenever `lids` is, and also for a wink, which the
    # judgement itself does not read. Both shut exactly when `lids` is "closed".
    eyes: tuple[int, int] | None = None


class _EyeTrack:
    """One eye: how open it has usually been in this session, and the step it is drawn at."""

    def __init__(self) -> None:
        self._samples: deque = deque()  # (t, ear) of open frames
        self._sampled_ms: int | None = None
        self._usual: float | None = None
        self._recent: deque = deque(maxlen=config.EYE_SMOOTH_FRAMES)
        self._open_step = EYE_USUAL

    def forget_recent(self) -> None:
        """The eye went unobserved: what it did before says nothing about the next frame."""
        self._recent.clear()
        self._open_step = EYE_USUAL

    def learn(self, t: int, ear: float) -> None:
        if self._sampled_ms is not None and (t - self._sampled_ms) < config.EYE_REF_SAMPLE_MS:
            return
        self._sampled_ms = t
        self._samples.append((t, ear))
        horizon = t - config.EYE_REF_WINDOW_MS
        while self._samples and self._samples[0][0] < horizon:
            self._samples.popleft()
        if len(self._samples) >= config.EYE_REF_MIN_SAMPLES:
            self._usual = median(e for _, e in self._samples)

    def step(self, ear: float, shut_below: float) -> int:
        if ear < shut_below:
            return EYE_SHUT  # at once: a lid shuts faster than three frames
        self._recent.append(ear)
        if self._usual is None or self._usual <= 0:
            return EYE_USUAL  # nothing to compare with yet
        opening = median(self._recent) / self._usual
        was = self._open_step
        if opening < config.EYE_NARROW_BELOW or (was == EYE_NARROW and opening < config.EYE_NARROW_UNTIL):
            now = EYE_NARROW
        else:
            now = EYE_USUAL  # however far above its usual opening: the display's eyes do not grow
        self._open_step = now
        return now


class EyeSteps:
    """How the expression LCD draws each of the user's eyes (DEC-049) — display only.

    An eye is shut below the threshold the judgement uses, applied to that eye alone. An
    open eye is narrowed or as usual by comparison with how open that eye has usually
    been in this session; the comparison is learned from frames where the lids were
    observed, never from a stored number."""

    def __init__(self) -> None:
        self._left = _EyeTrack()
        self._right = _EyeTrack()

    def forget_recent(self) -> None:
        self._left.forget_recent()
        self._right.forget_recent()

    def read(self, t: int, ear_left: float, ear_right: float, shut_below: float, learn: bool) -> tuple[int, int]:
        steps = (self._left.step(ear_left, shut_below), self._right.step(ear_right, shut_below))
        if learn:
            if steps[0] != EYE_SHUT:
                self._left.learn(t, ear_left)
            if steps[1] != EYE_SHUT:
                self._right.learn(t, ear_right)
        return steps


@dataclass
class Detector:
    baseline: Baseline
    sensitivity: str = "standard"
    # --- closure state ---
    _in_run: bool = False  # the lids look closed right now (short flickers bridged)
    _last_lid_closed: int | None = None
    _closed_since: int | None = None  # start of the closure that is being *counted*
    _hold: Hold | None = None
    head_down_mute_until_ms: int = 0
    # --- the stretch that looks like sleep: the one thing that is confirmed (DEC-054) ---
    _sleep_since: int | None = None  # its first frame
    _sleep_last: int | None = None  # its latest frame that showed the signs
    _sleep_ms: int = 0  # observed time inside it that showed them
    _sleep_low_ms: int = 0  # ... of which with the head down and the lids hidden
    _sleep_counting: bool = False  # the previous frame showed them too: the interval counts
    _sleep_confirmed: bool = False  # this stretch already produced a confirmation
    _eyes_open_since: int | None = None  # the eyes have been clearly open since
    _yaws: deque = field(default_factory=deque)  # (t, yaw) of the last moments: is the head turning?
    # --- head pose ---
    _pose: deque = field(default_factory=deque)  # (t, pitch) of clearly-open frames
    _pose_last_ms: int | None = None
    _pose_ref: float | None = None
    # (t, pose) candidates for the most lowered open-eye pose of the last few minutes,
    # kept in decreasing order so the first one is that maximum.
    _pose_peaks: deque = field(default_factory=deque)
    # --- validity state ---
    _last_frame_ms: int | None = None
    _last_valid_ms: int | None = None
    _invalid_since: int | None = None
    _away_sent: bool = False
    # --- awake evidence (used while an event is open) ---
    _open_since: int | None = None
    _dip_since: int | None = None
    _input_since: int | None = None
    _awake_sent: bool = False
    # --- gating ---
    cooldown_until_ms: int = 0
    event_open: bool = False
    _level: Level = "normal"
    _face: FaceState = "ok"
    # --- the expression LCD's eyes (display only, DEC-049) ---
    _eyes: EyeSteps = field(default_factory=EyeSteps)

    @property
    def close_threshold(self) -> float:
        return config.CLOSE_THRESHOLDS.get(self.sensitivity, config.CLOSE_THRESHOLDS["standard"])

    @property
    def pose_ref(self) -> float:
        """Head pitch at which the eyes have recently been seen open (the working pose).

        Until this session has seen enough open-eye frames, the calibrated pitch stands in.
        After that the calibration is not consulted: it may have been taken with the camera
        somewhere else."""
        return self._pose_ref if self._pose_ref is not None else self.baseline.pitch_deg

    # ------------------------------------------------------------------ public API
    def feed(self, frame: Frame) -> DetectorOutput:
        out = DetectorOutput()
        t = frame.t_ms
        gap_broken = self._last_frame_ms is not None and (t - self._last_frame_ms) > config.MAX_FRAME_GAP_MS
        self._last_frame_ms = t
        self._expire_sleep(t)

        if gap_broken:
            # The stretch without frames is unobserved time: continuity is lost.
            self._reset_continuous()
            self._eyes.forget_recent()

        if not frame.valid or frame.ear is None or frame.pitch_deg is None or frame.yaw_deg is None:
            if frame.invalid_reason == "turned":
                self._on_turned(t)
            else:
                self._on_invalid(t)
            self._track_input(frame, t, out)
            out.eyes = self._wink(frame)
            if out.eyes is None:
                self._eyes.forget_recent()
            return self._finish(out, t)

        self._invalid_since = None
        self._last_valid_ms = t
        self._away_sent = False
        self._face = "ok"

        r = self.baseline.ratio(frame.ear)
        head_low = frame.pitch_deg - self.pose_ref
        lowered = head_low >= config.HEAD_LOW_DEG
        typing = frame.input_idle_ms is not None and frame.input_idle_ms < config.INPUT_ACTIVE_MS
        out.r = r
        out.pitch_down_deg = head_low

        self._update_closure(t, r, lowered, typing)
        if r >= self.close_threshold:
            out.lids = "open"
        elif self._hold is None:  # the same frames the closure timer counts
            out.lids = "closed"
        out.eyes = self._eye_steps(frame, out.lids, lowered)
        self._update_sleep(t, r, lowered, typing, frame.yaw_deg)
        self._update_awake_hold(t, r, out)
        self._track_input(frame, t, out)
        self._update_pose(t, frame.pitch_deg, r)

        closed_for = (t - self._closed_since) if self._closed_since is not None else 0
        self._level = "suspect" if closed_for >= config.SUSPECT_MS else "normal"
        # While an alert is open, staying head-down with hidden eyes is still no sign of waking.
        still_asleep = self._sleep_counting and self._sleep_ms >= config.SUSPECT_MS
        out.drowsy_evidence = closed_for >= config.SUSPECT_MS or (self.event_open and still_asleep)

        if not self.event_open and t >= self.cooldown_until_ms:
            if self._sleep_ms >= config.SLEEP_CONFIRM_MS and not self._sleep_confirmed:
                # One stretch = one event. It goes on being watched while the alert is open
                # and is thrown away when the event closes: the next alert needs a new minute.
                self._sleep_confirmed = True
                out.confirmed = "head_down" if 2 * self._sleep_low_ms > self._sleep_ms else "eye_closure"
                out.onset_ms = self._sleep_since
        return self._finish(out, t)

    def tick(self, now_ms: int) -> DetectorOutput:
        """Advance time-based state when no frame arrived (camera stall is unobserved time)."""
        out = DetectorOutput()
        self._expire_sleep(now_ms)
        if self._last_frame_ms is not None and (now_ms - self._last_frame_ms) > config.MAX_FRAME_GAP_MS:
            self._reset_continuous()
            self._eyes.forget_recent()
            if self._invalid_since is None:
                self._invalid_since = self._last_valid_ms if self._last_valid_ms is not None else self._last_frame_ms
        return self._finish(out, now_ms)

    def open_event(self) -> None:
        self.event_open = True
        self._open_since = None
        self._dip_since = None
        self._input_since = None
        self._awake_sent = False

    def close_event(self, now_ms: int, *, reason: str | None = None, false_alarm: bool = False) -> None:
        """No re-confirmation for 60 s after an event ends (FR-14)."""
        self.event_open = False
        self.cooldown_until_ms = now_ms + config.COOLDOWN_MS
        self._end_sleep()  # a new alert needs a new full stretch
        if reason == "head_down" and false_alarm:
            # "I was reading / writing": stop guessing from the head-down posture for a while.
            self.head_down_mute_until_ms = now_ms + config.HEAD_DOWN_MUTE_MS
        self._open_since = None
        self._dip_since = None
        self._input_since = None

    @property
    def level(self) -> Level:
        return self._level

    @property
    def face(self) -> FaceState:
        return self._face

    @property
    def hold(self) -> Hold | None:
        return self._hold

    # Read-only views for the detection check window. They change nothing.
    def counted_closure_ms(self, now_ms: int) -> int:
        """How long the closure that is being counted has lasted (0 when none)."""
        return max(0, now_ms - self._closed_since) if self._closed_since is not None else 0

    def sleep_ms(self, now_ms: int) -> int:
        """Observed time that has looked like sleep in the stretch being counted (0 when
        none). It is confirmed at config.SLEEP_CONFIRM_MS."""
        if self._sleep_last is None or (now_ms - self._sleep_last) > config.SLEEP_GAP_MS:
            return 0
        return self._sleep_ms

    # ------------------------------------------------------------------ internals
    def _finish(self, out: DetectorOutput, t: int) -> DetectorOutput:
        if self._invalid_since is not None:
            missing = t - self._invalid_since
            if missing >= config.AWAY_MS:
                self._face = "away"
                if not self._away_sent:
                    self._away_sent = True
                    out.away_notice = True
            elif missing >= config.UNRECOGNIZED_MS:
                self._face = "unrecognized"
        out.level = self._level
        out.face = self._face
        out.hold = self._hold
        return out

    # The expression LCD's eyes. Nothing below changes what is judged.
    def _eye_steps(self, frame: Frame, lids: Lids | None, lowered: bool) -> tuple[int, int] | None:
        if lids is None:
            self._eyes.forget_recent()
            return None
        if lids == "closed":
            return (EYE_SHUT, EYE_SHUT)  # the display shuts both eyes exactly when the closure is counted
        # A source without readings per eye (a synthetic frame) has two equal eyes.
        left = frame.ear_left if frame.ear_left is not None else frame.ear
        right = frame.ear_right if frame.ear_right is not None else frame.ear
        # With the head down the lids are partly hidden: such frames do not teach what "usual" is.
        return self._eyes.read(frame.t_ms, left, right, self.close_threshold * self.baseline.ear_open, learn=not lowered)

    def _wink(self, frame: Frame) -> tuple[int, int] | None:
        """One eye far smaller than the other is "hidden" for the judgement. With the face
        toward the camera and the head up it is drawn as it reads: one eye shut, one open."""
        if frame.invalid_reason != "occluded" or frame.ear_left is None or frame.ear_right is None:
            return None
        if frame.yaw_deg is None or abs(frame.yaw_deg) > config.WINK_MAX_YAW_DEG:
            return None  # turned: the far eye only looks smaller
        if frame.pitch_deg is None or (frame.pitch_deg - self.pose_ref) >= config.HEAD_LOW_DEG:
            return None
        shut_below = self.close_threshold * self.baseline.ear_open
        return self._eyes.read(frame.t_ms, frame.ear_left, frame.ear_right, shut_below, learn=False)

    def _reset_continuous(self) -> None:
        self._in_run = False
        self._last_lid_closed = None
        self._closed_since = None
        self._open_since = None
        self._dip_since = None
        self._hold = None
        self._level = "normal"
        # Unobserved time is not time asleep: the stretch only pauses, and the interval up
        # to the next frame is not added to it.
        self._sleep_counting = False
        self._eyes_open_since = None

    def _end_sleep(self) -> None:
        self._sleep_since = None
        self._sleep_last = None
        self._sleep_ms = 0
        self._sleep_low_ms = 0
        self._sleep_counting = False
        self._sleep_confirmed = False

    def _expire_sleep(self, t: int) -> None:
        """A stretch with no sign of sleep for longer than the allowed break is over."""
        if self._sleep_last is not None and (t - self._sleep_last) > config.SLEEP_GAP_MS:
            self._end_sleep()

    def _on_invalid(self, t: int) -> None:
        # Never interpolated as closure (FR-13): timers stop, judgement is held.
        self._reset_continuous()
        if self._invalid_since is None:
            self._invalid_since = self._last_valid_ms if self._last_valid_ms is not None else t

    def _on_turned(self, t: int) -> None:
        # The face is there but turned away (e.g. toward a teacher at the side): the eyes are
        # not judged, and this is not "nobody in front of the camera".
        self._reset_continuous()
        self._invalid_since = None
        self._last_valid_ms = t
        self._away_sent = False
        self._face = "ok"
        self._hold = "turned"
        self._end_sleep()  # turning the head away is not what a sleeper does

    def _update_closure(self, t: int, r: float, lowered: bool, typing: bool) -> None:
        lid_closed = r < self.close_threshold
        if lid_closed:
            self._last_lid_closed = t
        bridged = (
            self._in_run
            and not lid_closed
            and r < config.REOPEN_RATIO
            and self._last_lid_closed is not None
            and (t - self._last_lid_closed) <= config.CLOSE_BRIDGE_MS
        )
        if not (lid_closed or bridged):
            self._in_run = False
            self._closed_since = None
            self._hold = None
            return

        self._in_run = True
        carried = self._closed_since is not None and (t - self._closed_since) >= config.SUSPECT_MS
        if typing:
            # Hands on the keyboard or mouse: the user is working with lowered eyes.
            self._closed_since = None
            self._hold = "typing"
        elif lowered and not carried:
            # Head down: the eye is hidden from the camera, open or not. Judgement is held.
            self._closed_since = None
            self._hold = "looking_down"
        else:
            if self._closed_since is None:
                self._closed_since = t
            self._hold = None

    def _update_sleep(self, t: int, r: float, lowered: bool, typing: bool, yaw: float) -> None:
        """The stretch that is confirmed after a minute (DEC-054): the eyes not seen open,
        the hands off the PC, the head not turning.

        A frame shows the signs when the lids are counted as closed, or when the head is
        down with the lids hidden (lid values are noisy at steep angles, so there anything
        short of clearly open counts). Only the time between two such frames in a row is
        added. Proof of being awake ends the stretch; a moment that shows neither — the
        face lost, half-open eyes with the head up — only pauses it."""
        yaws = self._yaws
        yaws.append((t, yaw))
        horizon = t - config.SLEEP_TURN_WINDOW_MS
        while yaws[0][0] < horizon:
            yaws.popleft()
        turning = (max(y for _, y in yaws) - min(y for _, y in yaws)) >= config.SLEEP_TURN_DEG
        open_now = r >= config.REOPEN_RATIO
        if not open_now:
            self._eyes_open_since = None
        elif self._eyes_open_since is None:
            self._eyes_open_since = t
        seen_open = open_now and (t - self._eyes_open_since) > config.SLEEP_OPEN_BREAK_MS
        if typing or turning or seen_open:
            self._end_sleep()
            return

        counted = self._closed_since is not None  # the lids are seen closed
        hidden = not counted and lowered and not open_now  # head down: the lids cannot be seen
        if hidden:
            self._hold = "looking_down"
        # After "I was reading" the head-down posture alone is not taken for sleep for a while.
        if not (counted or (hidden and t >= self.head_down_mute_until_ms)):
            self._sleep_counting = False
            return
        if self._sleep_since is None:
            self._sleep_since = t
        elif self._sleep_counting:
            step = t - self._sleep_last
            self._sleep_ms += step
            if hidden:
                self._sleep_low_ms += step
        self._sleep_last = t
        self._sleep_counting = True

    def _update_pose(self, t: int, pitch: float, r: float) -> None:
        if r < config.REOPEN_RATIO:
            return
        if self._pose_last_ms is not None and (t - self._pose_last_ms) < config.OPEN_POSE_SAMPLE_MS:
            return
        self._pose_last_ms = t
        self._pose.append((t, pitch))
        horizon = t - config.OPEN_POSE_WINDOW_MS
        while self._pose and self._pose[0][0] < horizon:
            self._pose.popleft()
        if len(self._pose) >= POSE_MIN_SAMPLES:
            ordered = sorted(p for _, p in self._pose)
            recent = ordered[min(len(ordered) - 1, int(config.OPEN_POSE_PERCENTILE * len(ordered)))]
            # Remember the most lowered open-eye pose of the last few minutes (the screen pose).
            peaks = self._pose_peaks
            while peaks and peaks[-1][1] <= recent:
                peaks.pop()
            peaks.append((t, recent))
            oldest = t - config.OPEN_POSE_MEMORY_MS
            while peaks[0][0] < oldest:
                peaks.popleft()
            # Watching the teacher (head raised) must not make the screen pose look "lowered":
            # the reference stays within the slack of that remembered pose. The anchor is what
            # this session saw, never the stored calibration, which goes stale as soon as the
            # laptop or the camera is moved.
            self._pose_ref = max(recent, peaks[0][1] - POSE_SLACK_DEG)

    def _update_awake_hold(self, t: int, r: float, out: DetectorOutput) -> None:
        """Eyes seen clearly open for 3 s — toward the screen or the teacher alike (FR-20).
        Where the eyes are hidden (head down, turned away) r is never "clearly open"."""
        if not self.event_open:
            self._open_since = None
            self._dip_since = None
            return
        if r >= config.REOPEN_RATIO:
            self._dip_since = None
            if self._open_since is None:
                self._open_since = t
        else:
            # A dip no longer than a blink (0.2 s) does not break the hold (DECISION D-03).
            if self._open_since is not None:
                if self._dip_since is None:
                    self._dip_since = t
                if (t - self._dip_since) > config.BLINK_IGNORE_MS:
                    self._open_since = None
                    self._dip_since = None
        if (
            self._open_since is not None
            and self._dip_since is None
            and (t - self._open_since) >= config.AWAKE_HOLD_MS
            and not self._awake_sent
        ):
            self._awake_sent = True
            out.awake_estimated = True

    def _track_input(self, frame: Frame, t: int, out: DetectorOutput) -> None:
        """Someone who keeps typing or moving the mouse for 3 s during an alert is awake."""
        if not self.event_open or frame.input_idle_ms is None:
            self._input_since = None
            return
        if frame.input_idle_ms < config.INPUT_CONTINUOUS_MS:
            if self._input_since is None:
                self._input_since = t
            if (t - self._input_since) >= config.INPUT_AWAKE_MS and not self._awake_sent:
                self._awake_sent = True
                out.awake_estimated = True
        else:
            self._input_since = None


# ---------------------------------------------------------------------------- calibration
@dataclass
class CalibrationResult:
    ok: bool
    valid_ratio: float
    reason: str | None
    baseline: Baseline | None


class Calibrator:
    """15 s frontal open eyes + 5 s natural blinking (FR-10).

    The baseline is the median EAR of the open-eye phase and the median head pose.
    Frames whose gap to the previous one exceeds 250 ms count as invalid.
    """

    def __init__(self, started_ms: int) -> None:
        self.started_ms = started_ms
        self._total = 0
        self._valid = 0
        self._open_ears: list[float] = []
        self._pitches: list[float] = []
        self._yaws: list[float] = []
        self._blink_min: float | None = None
        self._last_ms: int | None = None

    @property
    def duration_ms(self) -> int:
        return config.CALIB_OPEN_MS + config.CALIB_BLINK_MS

    def step(self, now_ms: int) -> str:
        return "open_eyes" if (now_ms - self.started_ms) < config.CALIB_OPEN_MS else "blink"

    def done(self, now_ms: int) -> bool:
        return (now_ms - self.started_ms) >= self.duration_ms

    @property
    def valid_ratio(self) -> float:
        return (self._valid / self._total) if self._total else 0.0

    def feed(self, frame: Frame) -> None:
        elapsed = frame.t_ms - self.started_ms
        if elapsed < 0 or elapsed >= self.duration_ms:
            return
        gap_broken = self._last_ms is not None and (frame.t_ms - self._last_ms) > config.MAX_FRAME_GAP_MS
        self._last_ms = frame.t_ms
        self._total += 1
        if gap_broken or not frame.valid or frame.ear is None or frame.pitch_deg is None or frame.yaw_deg is None:
            return
        self._valid += 1
        if elapsed < config.CALIB_OPEN_MS:
            self._open_ears.append(frame.ear)
            self._pitches.append(frame.pitch_deg)
            self._yaws.append(frame.yaw_deg)
        else:
            self._blink_min = frame.ear if self._blink_min is None else min(self._blink_min, frame.ear)

    def result(self) -> CalibrationResult:
        ratio = self.valid_ratio
        if self._total == 0 or not self._open_ears:
            return CalibrationResult(False, ratio, "camera_error" if self._total == 0 else "low_valid", None)
        if ratio < config.CALIB_MIN_VALID_RATIO:
            return CalibrationResult(False, ratio, "low_valid", None)
        ear_open = float(median(self._open_ears))
        if ear_open <= 0:
            return CalibrationResult(False, ratio, "low_valid", None)
        baseline = Baseline(
            ear_open=ear_open,
            pitch_deg=float(median(self._pitches)),
            yaw_deg=float(median(self._yaws)),
            valid_ratio=ratio,
        )
        return CalibrationResult(True, ratio, None, baseline)


def frames_from(samples: Iterable[tuple[int, float | None, float, float]]) -> list[Frame]:
    """Helper for fixtures: (t_ms, ear_or_None, pitch, yaw) -> frames. None ear = no face."""
    out: list[Frame] = []
    for t, ear, pitch, yaw in samples:
        if ear is None:
            out.append(Frame.invalid(t))
        else:
            out.append(Frame(t_ms=t, valid=True, ear=ear, pitch_deg=pitch, yaw_deg=yaw))
    return out
