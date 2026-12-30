"""State and payload of the detection check. Pure logic: the orchestrator owns the camera,
the phase and the lock; this class only keeps the check's own state and builds what the
window draws."""

from __future__ import annotations

from .. import config
from ..detection import Baseline, Detector, DetectorOutput, Frame

Mode = str  # "dry_run" | "session"

# Frame.invalid_reason -> the smaller vocabulary of the preview contract.
_PREVIEW_REASON = {
    "no_face": "no_face",
    "multi_face": "multi_face",
    "low_confidence": "low_confidence",
    "occluded": "occluded",
    "eye_width_zero": "occluded",
    "turned": "occluded",
    "frame_gap": "frame_gap",
}


class CheckProbe:
    def __init__(self) -> None:
        # A check window is open and wants the stream (dry run or session alike).
        self.watching = False
        # Dry run only: a detector of its own, never the session's.
        self.detector: Detector | None = None
        self.started_ms = 0
        # Confirmations seen since the window started watching. A counter survives the
        # throttling of the stream; a per-frame flag would not.
        self.confirmations = 0
        self.last_reason: str | None = None
        self._last_emit_ms = -(10**12)

    # ------------------------------------------------------------------ watching
    def watch(self) -> None:
        if not self.watching:
            self.confirmations = 0
            self.last_reason = None
        self.watching = True

    def unwatch(self) -> None:
        self.watching = False

    # ------------------------------------------------------------------ dry run
    @property
    def dry_run(self) -> bool:
        return self.detector is not None

    def begin(self, baseline: Baseline, sensitivity: str, now_ms: int) -> None:
        self.detector = Detector(baseline, sensitivity)
        self.started_ms = now_ms

    def end(self) -> None:
        self.detector = None

    def expired(self, now_ms: int) -> bool:
        """A forgotten check must not keep the camera on for hours."""
        return self.dry_run and (now_ms - self.started_ms) >= config.CHECK_MAX_MS

    # ------------------------------------------------------------------ stream
    def note(self, out: DetectorOutput) -> None:
        if out.confirmed:
            self.confirmations += 1
            self.last_reason = out.confirmed

    def payload(self, frame: Frame, preview: dict | None, out: DetectorOutput, det: Detector, mode: Mode) -> dict | None:
        """The preview frame plus what the detector made of it. None = throttled."""
        t = frame.t_ms
        if t - self._last_emit_ms < 1000 // config.PREVIEW_FPS:
            return None
        self._last_emit_ms = t
        if preview is not None:
            body = dict(preview)
        else:
            body = {
                "valid": frame.valid,
                "reason": None if frame.valid else _PREVIEW_REASON.get(frame.invalid_reason or "no_face", "no_face"),
                "points": [],
                "eyes": [],
                "ear": round(frame.ear, 4) if frame.ear is not None else None,
                "pitch_deg": round(frame.pitch_deg, 1) if frame.pitch_deg is not None else None,
                "yaw_deg": round(frame.yaw_deg, 1) if frame.yaw_deg is not None else None,
            }
        body["r"] = round(out.r, 3) if out.r is not None else None
        sensitivity = det.sensitivity if det.sensitivity in config.CLOSE_THRESHOLDS else "standard"
        body["check"] = {
            "mode": mode,
            "level": out.level,
            "face": out.face,
            "hold": out.hold,
            "closed_ms": det.counted_closure_ms(t),
            # Observed time that has looked like sleep; confirmed at limits.confirm_ms (DEC-054).
            "asleep_ms": det.sleep_ms(t),
            "confirmations": self.confirmations,
            "last_reason": self.last_reason,
            "pitch_down_deg": round(out.pitch_down_deg, 1) if out.pitch_down_deg is not None else None,
            # Elapsed time only — never which key or where the pointer is.
            "input_idle_ms": frame.input_idle_ms,
            "cooldown_ms": max(0, det.cooldown_until_ms - t),
            "event_open": det.event_open,
            "sensitivity": sensitivity,
            "limits": {
                "close_r": det.close_threshold,
                "open_r": config.REOPEN_RATIO,
                "suspect_ms": config.SUSPECT_MS,
                "confirm_ms": config.SLEEP_CONFIRM_MS,
                "head_low_deg": config.HEAD_LOW_DEG,
                "turned_yaw_deg": config.TURNED_YAW_DEG,
                "input_active_ms": config.INPUT_ACTIVE_MS,
            },
        }
        return body
