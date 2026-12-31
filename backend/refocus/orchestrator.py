"""Orchestrator — the single writer of session, event, alert and recording state.

Device threads only post messages; this class consumes them (pump), advances time-based
rules (tick) and executes API commands, all under one lock. Alerts, storage and the
recovery worker are decoupled: a slow push or a failed write never blocks detection.

Audio (DECISION DEC-048): a session with recording permission is recorded whole, to one
file, from its first sample to its stop. Drowsiness events own no audio; they are marks on
that recording's timeline. Transcription and the summary run once, after the session stops.

Input priority when several things are due at the same monotonic time (SPEC 9.2):
  stop / consent revocation > user confirmation > stable open eyes > timeout > escalation
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Callable

from . import config
from .alerts import ALERT_MESSAGE, ALERT_MESSAGE_REPEAT, STAGES, TEST_MESSAGE, AlertPlan, PushResult
from .check import CheckProbe
from .clock import Clock, iso
from .config import Paths
from .db import Database
from .detection import Baseline, Calibrator, Detector, DetectorOutput, Frame
from .errors import ApiError
from .jobs import JobManager
from .keystore import SECRET_NAMES, masked_view
from .lcd import NullLcd
from .recording import SAMPLES_PER_MS, SessionRecorder, seal_part
from .sources import DeviceError
from .storage import Storage
from .stt import model_ready

log = logging.getLogger("refocus.orchestrator")

ACTIVE_PHASES = ("MONITORING", "ALERTING")
SESSION_PHASES = ("MONITORING", "ALERTING", "PAUSED", "DEVICE_ERROR")
PERSIST_EVERY_MS = 5000

# Entries of the error list that only report something already over, with nothing left to put
# right. Reading one on the 오류·연결 screen takes it off the list (DEC-057). Every other entry
# is a problem that still stands: it stays listed until the problem itself is gone.
ACKNOWLEDGED_BY_READING = frozenset({"crash_recovered"})

DEFAULT_SETTINGS: dict[str, Any] = {
    "sensitivity": "standard",
    "retention_days": config.DEFAULT_RETENTION_DAYS,
    "prevent_sleep": False,
    "camera_id": None,
    "mic_id": None,
    "summary_model": config.DEFAULT_SUMMARY_MODEL,
    "monthly_budget_usd": config.DEFAULT_MONTHLY_BUDGET_USD,
    # Expression LCD drawn turned 180 degrees, for a board mounted with its USB connector on
    # the right (DEC-046). Stored whether or not a display is connected.
    "lcd_flip": False,
    # Which eyes the expression LCD draws, one of config.LCD_DESIGNS (DEC-050). Stored
    # whether or not a display is connected.
    "lcd_design": config.DEFAULT_LCD_DESIGN,
}


@dataclass
class SessionState:
    sid: str
    origin_ms: int  # monotonic origin; every stored *_ms is relative to it
    start_utc: datetime
    recording: str
    external_summary: bool
    simulated: bool
    interval_begin_ms: int | None = None
    closed_active_ms: int = 0
    pause_reason: str | None = None
    event_count: int = 0
    last_persist_ms: int = 0
    # The whole-session recording (DEC-048). None without permission, before the microphone
    # has opened once, after permission was withdrawn, or when a write failed.
    recorder: SessionRecorder | None = None
    cid: str | None = None

    def rel(self, abs_ms: int) -> int:
        return abs_ms - self.origin_ms

    def active_ms(self, now_ms: int) -> int:
        open_part = (now_ms - self.interval_begin_ms) if self.interval_begin_ms is not None else 0
        return self.closed_active_ms + max(0, open_part)

    def utc_at(self, abs_ms: int) -> datetime:
        return self.start_utc + timedelta(milliseconds=abs_ms - self.origin_ms)


@dataclass
class OpenEvent:
    eid: str
    detected_ms: int
    reason: str
    plan: AlertPlan


class Orchestrator:
    def __init__(
        self,
        *,
        db: Database,
        clock: Clock,
        paths: Paths,
        secrets: Any,
        camera: Any,
        mic: Any,
        push: Any,
        executor: Any,
        toolkit: Any = None,
        build: str = "release",
        sync_io: bool = False,
        activity: Callable[[], int | None] | None = None,
        lcd: Any = None,
    ) -> None:
        # Optional expression LCD (DEC-046): told only whether an event is open.
        self.lcd = lcd if lcd is not None else NullLcd()
        self.db = db
        self.clock = clock
        self.paths = paths
        self.secrets = secrets
        self.camera = camera
        self.mic = mic
        self.push = push
        self.toolkit = toolkit
        self.build = build
        self.sync_io = sync_io
        # Time since the last keyboard / mouse input (never the input itself). D-24.
        self.activity = activity
        self.lock = threading.RLock()
        self.storage = Storage(db, paths, clock)
        # FR-36 (dev build only): which external pieces are replaced by local stand-ins.
        self.stub_flags: dict[str, bool] = {"api": False, "stt": False}
        self.sim_inputs = False
        self.jobs = JobManager(
            db, clock, paths, executor, secrets, stub_flags=lambda: self.stub_flags, on_change=self._mark_dirty
        )

        self.phase = "IDLE"
        self.session: SessionState | None = None
        self.detector: Detector | None = None
        self.event: OpenEvent | None = None
        self._calib: Calibrator | None = None
        self._calib_last: dict | None = None
        self._calib_baseline_tmp: Baseline | None = None
        # Detection check window: watches the detector, or dry-runs one outside a session.
        self.check = CheckProbe()
        self._errors: dict[str, dict] = {}
        self._notice: dict | None = None
        self._face = "ok"
        self._level = "normal"
        self._hold: str | None = None
        self._mic_state = "off"  # off | on | error
        self._mic_reason: str | None = None
        self._cam_error: str | None = None
        self._cam_gen = 0
        self._mic_gen = 0
        self._last_frame_ms: int | None = None
        self._last_evidence = False
        self._last_preview_ms = 0
        self._seq = 0
        self._dirty = False
        self._last_publish_ms = -10**12
        self._last_maint_ms = -10**12
        self._listeners: list[Callable[[str, dict], None]] = []
        self._inbox: "queue.SimpleQueue[tuple]" = queue.SimpleQueue()
        self._wake = threading.Event()
        self._io = None if sync_io else ThreadPoolExecutor(max_workers=3, thread_name_prefix="refocus-io")
        self._thread: threading.Thread | None = None
        self._stopping = False
        self._secret_flags = {"pushover": False, "openai": False}
        self.lcd.set_flip(bool(self._setting("lcd_flip")))
        stored_design = self._setting("lcd_design")
        # A value this build does not know (a design removed later, an edited database) is the default.
        self.lcd.set_design(stored_design if stored_design in config.LCD_DESIGNS else config.DEFAULT_LCD_DESIGN)

    # ================================================================== lifecycle
    def startup(self) -> None:
        with self.lock:
            crashed = self.storage.recover()
            self.jobs.recover_on_start()
            # A recording sealed after an unclean stop is processed like any other; the summary
            # still needs that session's consent and the budget, checked when it is sent.
            for sid in self.storage.recovered:
                self.jobs.enqueue(sid)
            if crashed:
                now = iso(self.clock.utc_now())
                self._notice = {"code": "recovered_from_crash", "since_utc": now}
                self._errors["crash_recovered"] = {"code": "crash_recovered", "since_utc": now, "detail": None}
            self.storage.expire(self._setting("retention_days"), self.jobs)
            self.refresh_secret_flags()

    def start_loop(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="refocus-orchestrator", daemon=True)
        self._thread.start()
        self.lcd.start()

    def _loop(self) -> None:
        while not self._stopping:
            self._wake.wait(config.TICK_S)
            self._wake.clear()
            try:
                self.pump()
                self.tick()
            except Exception:  # keep detection alive; details go to the log without user content
                log.exception("orchestrator loop error")

    def shutdown(self) -> None:
        """App quit: release devices, checkpoint work, stop children (FR-07)."""
        with self.lock:
            if self.phase == "CALIBRATING":
                self._end_calibration(None)
            if self.phase == "CHECKING":
                self._end_check()
            if self.session is not None:
                # Sealing the recording is handed to the I/O pool; it is waited for below.
                self._stop_session(self.clock.now_ms())
        self._stopping = True
        self._wake.set()
        if self._thread is not None:
            self._thread.join(2.0)
        if self._io is not None:
            self._io.shutdown(wait=True, cancel_futures=False)
        self.lcd.close()
        with self.lock:
            self.pump()
            self.jobs.shutdown()
            self.db.checkpoint()

    def add_listener(self, fn: Callable[[str, dict], None]) -> None:
        self._listeners.append(fn)

    def post(self, msg: tuple) -> None:
        """Thread-safe entry for device and I/O threads."""
        self._inbox.put(msg)
        self._wake.set()

    def pump(self) -> None:
        with self.lock:
            while True:
                try:
                    msg = self._inbox.get_nowait()
                except queue.Empty:
                    break
                self._handle(msg)
            self._flush()

    def _handle(self, msg: tuple) -> None:
        kind = msg[0]
        if kind == "frame":
            if msg[1] == self._cam_gen:
                self.on_frame(msg[2], msg[3] if len(msg) > 3 else None)
        elif kind == "cam_error":
            if msg[1] == self._cam_gen:
                self.on_camera_error(msg[2])
        elif kind == "audio":
            if msg[1] == self._mic_gen:
                self.on_audio(msg[2])
        elif kind == "audio_start":
            if msg[1] == self._mic_gen:
                self.on_audio_start(msg[2])
        elif kind == "audio_gap":
            if msg[1] == self._mic_gen:
                self.on_audio_gap(msg[2])
        elif kind == "mic_lost":
            if msg[1] == self._mic_gen:
                self.on_mic_lost()
        elif kind == "push_result":
            self._on_push_result(msg[1], msg[2], msg[3])
        elif kind == "sealed":
            self._on_sealed(*msg[1:])

    # ================================================================== settings
    def _setting(self, key: str) -> Any:
        return self.db.get_setting(key, DEFAULT_SETTINGS[key])

    def get_settings(self) -> dict:
        return {k: self._setting(k) for k in DEFAULT_SETTINGS}

    def update_settings(self, patch: dict) -> dict:
        checks: dict[str, Callable[[Any], bool]] = {
            "sensitivity": lambda v: v in config.CLOSE_THRESHOLDS,
            "retention_days": lambda v: v in config.RETENTION_CHOICES,
            "prevent_sleep": lambda v: isinstance(v, bool),
            "camera_id": lambda v: v is None or (isinstance(v, str) and len(v) <= 64),
            "mic_id": lambda v: v is None or (isinstance(v, str) and len(v) <= 64),
            "summary_model": lambda v: isinstance(v, str) and 0 < len(v) <= 80,
            "monthly_budget_usd": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 100,
            "lcd_flip": lambda v: isinstance(v, bool),
            "lcd_design": lambda v: isinstance(v, str) and v in config.LCD_DESIGNS,
        }
        for key, value in patch.items():
            if key not in checks or not checks[key](value):
                raise ApiError(422, "bad_request", f"invalid setting: {key}")
        with self.lock:
            with self.db.tx():
                for key, value in patch.items():
                    self.db.set_setting(key, value)
            if "sensitivity" in patch and self.detector is not None:
                self.detector.sensitivity = patch["sensitivity"]
            if "sensitivity" in patch and self.check.detector is not None:
                self.check.detector.sensitivity = patch["sensitivity"]
            if "retention_days" in patch:
                self.storage.expire(patch["retention_days"], self.jobs)
            if "lcd_flip" in patch:
                self.lcd.set_flip(patch["lcd_flip"])
            if "lcd_design" in patch:
                self.lcd.set_design(patch["lcd_design"])
            self._mark_dirty()
            self._flush()
            return self.get_settings()

    def refresh_secret_flags(self) -> None:
        self._secret_flags = {
            "pushover": bool(self.secrets.get("pushover_user_key") and self.secrets.get("pushover_app_token")),
            "openai": bool(self.secrets.get("openai_api_key")),
        }

    def secrets_view(self) -> dict:
        return {"masked": masked_view(self.secrets)}

    def set_secret(self, name: str, value: str | None) -> dict:
        if name not in SECRET_NAMES:
            raise ApiError(422, "bad_request")
        if value is not None and not (0 < len(value) <= 300):
            raise ApiError(422, "bad_request")
        with self.lock:
            if value is None:
                self.secrets.clear(name)
            else:
                self.secrets.set(name, value.strip())
            self.refresh_secret_flags()
            # A corrected key clears the matching auth error (S15: fix the key first).
            if name.startswith("pushover"):
                for code in ("push_auth", "push_not_configured", "push_request_failed"):
                    self._errors.pop(code, None)
                self.db.set_setting("mobile_check", "untested")
            else:
                self._errors.pop("summary_auth", None)
            self._mark_dirty()
            self._flush()
            return self.secrets_view()

    # ================================================================== errors / publish
    def _set_error(self, code: str, detail: str | None = None) -> None:
        if code not in self._errors:
            self._errors[code] = {"code": code, "since_utc": iso(self.clock.utc_now()), "detail": detail}
            self._mark_dirty()

    def _clear_error(self, *codes: str) -> None:
        for code in codes:
            if self._errors.pop(code, None) is not None:
                self._mark_dirty()

    def _mark_dirty(self) -> None:
        self._dirty = True

    def _flush(self) -> None:
        if self._dirty:
            self._publish()

    def _publish(self) -> dict:
        self._dirty = False
        self._seq += 1
        self._last_publish_ms = self.clock.now_ms()
        snap = self._build_snapshot()
        for fn in self._listeners:
            try:
                fn("snapshot", snap)
            except Exception:
                log.exception("listener failed")
        return snap

    def snapshot(self) -> dict:
        with self.lock:
            return self._build_snapshot()

    def _device_views(self) -> dict:
        if self.camera.is_open:
            cam = {"state": "on", "name": self.camera.name, "reason": None}
        elif self._cam_error:
            cam = {"state": "error", "name": self.camera.name, "reason": self._cam_error}
        else:
            cam = {"state": "off", "name": self.camera.name, "reason": "paused" if self.phase == "PAUSED" else None}
        if self._mic_state == "on":
            mic = {"state": "on", "name": self.mic.name, "reason": None}
        elif self._mic_state == "error":
            mic = {"state": "error", "name": self.mic.name, "reason": self._mic_reason or "disconnected"}
        else:
            reason = self._mic_reason
            if self.session is not None and self.session.recording != "permitted":
                reason = "no_consent"
            elif self.phase in ("PAUSED", "DEVICE_ERROR"):
                reason = "paused"
            mic = {"state": "off", "name": self.mic.name, "reason": reason}
        return {"camera": cam, "mic": mic}

    def _build_snapshot(self) -> dict:
        now = self.clock.now_ms()
        s = self.session
        session = None
        if s is not None:
            session = {
                "sid": s.sid,
                "started_utc": iso(s.start_utc),
                "active_ms": s.active_ms(now),
                "ticking": s.interval_begin_ms is not None,
                "recording": s.recording,
                "external_summary": s.external_summary,
                "pause_reason": s.pause_reason,
                "event_count": s.event_count,
                # How much of the session is on disk so far. None: nothing is being recorded.
                "recorded_ms": (s.recorder.samples // SAMPLES_PER_MS) if s.recorder is not None else None,
            }
        event = None
        if self.event is not None and s is not None:
            ev = self.event
            event = {
                "eid": ev.eid,
                "detected_utc": iso(s.utc_at(ev.detected_ms)),
                "elapsed_ms": max(0, now - ev.detected_ms),
                "reason": ev.reason,
                "stages": {st: ("requested" if v == "running" else v) for st, v in ev.plan.status.items()},
                "pc_alert": ev.plan.pc_shown,
            }
        device_key = self.camera.device_key(self._setting("camera_id"))
        base = self.db.one("SELECT * FROM baseline WHERE device_id = ?", (device_key,))
        calibration = {
            "has_baseline": base is not None,
            "device_name": base["device_name"] if base else None,
            "calibrated_utc": base["calibrated_utc"] if base else None,
            "running": self.phase == "CALIBRATING",
            "step": None,
            "elapsed_ms": 0,
            "valid_ratio": None,
            "last_result": self._calib_last,
        }
        if self.phase == "CALIBRATING":
            if self._calib is None:
                calibration["step"] = "position"
            else:
                calibration["step"] = self._calib.step(now)
                calibration["elapsed_ms"] = min(self._calib.duration_ms, now - self._calib.started_ms)
                calibration["valid_ratio"] = round(self._calib.valid_ratio, 4)
        storage = self.storage.view(now)
        if storage["blocked"]:
            self._errors.setdefault(
                "storage_blocked",
                {"code": "storage_blocked", "since_utc": iso(self.clock.utc_now()), "detail": storage["reason"]},
            )
        else:
            self._errors.pop("storage_blocked", None)
        stt_ready = bool(self.stub_flags.get("stt")) or model_ready(self.paths.stt_model)
        unseen = self.db.scalar(
            "SELECT COUNT(*) FROM session s JOIN job j ON j.sid = s.sid"
            " WHERE s.seen = 0 AND s.deleting = 0 AND j.phase = 'COMPLETED'"
        )
        notice = self._notice
        if self.jobs.overflow_notice and notice is None:
            notice = {"code": "queue_overflow", "since_utc": iso(self.clock.utc_now())}
        return {
            "version": 1,
            "seq": self._seq,
            "build": self.build,
            "phase": self.phase,
            "session": session,
            "devices": self._device_views(),
            "detection": {"level": self._level, "face": self._face, "hold": self._hold},
            "event": event,
            "jobs": self.jobs.views(),
            "calibration": calibration,
            "setup": {
                "onboarded": bool(self.db.get_setting("onboarded", False)),
                "pushover_configured": self._secret_flags["pushover"] or (self.build == "dev" and self.stub_flags["api"]),
                "openai_configured": self._secret_flags["openai"] or (self.build == "dev" and self.stub_flags["api"]),
                "mobile_check": self.db.get_setting("mobile_check", "untested"),
                "stt_model": "ready" if stt_ready else "missing",
            },
            "storage": storage,
            "unseen_notes": int(unseen or 0),
            "notice": notice,
            "errors": sorted(self._errors.values(), key=lambda e: e["since_utc"]),
        }

    def _command_result(self) -> dict:
        return self._publish()

    # ================================================================== devices
    def _sync_preview_image(self) -> None:
        """The camera adds an on-screen image to its previews only while a screen that shows
        it is open: the calibration screen, or the detection check window (DEC-008)."""
        self.camera.preview_image = self.phase == "CALIBRATING" or self.check.watching

    def _open_camera(self) -> None:
        self._sync_preview_image()
        self._cam_gen += 1
        self._cam_error = None
        self._last_frame_ms = None
        self._last_evidence = False
        try:
            self.camera.open(self._setting("camera_id"), self.post, self._cam_gen)
        except DeviceError as exc:
            self._cam_error = exc.code
            self._set_error("camera_busy" if exc.code == "busy" else "camera_disconnected", exc.code)
            raise
        self._clear_error("camera_disconnected", "camera_busy")

    def _close_camera(self) -> None:
        self._cam_gen += 1
        self.camera.close()

    def _open_mic(self) -> None:
        """Mic problems never block detection: the session degrades to detection-only (S02).
        The microphone is opened only to record, so there must be a file to record into."""
        self._mic_gen += 1
        if self.storage.check_write(0) is not None:
            self._mic_state, self._mic_reason = "off", "storage_blocked"
            return
        if not self._ensure_recorder():
            self._mic_state, self._mic_reason = "off", "write_failed"
            return
        try:
            self.mic.open(self._setting("mic_id"), self.post, self._mic_gen)
        except DeviceError as exc:
            self._mic_state, self._mic_reason = "error", exc.code
            self._set_error("mic_disconnected", exc.code)
            return
        self._mic_state, self._mic_reason = "on", None
        self._clear_error("mic_disconnected")

    def _close_mic(self, reason: str | None = None) -> None:
        """Stops capture. What is already on disk stays: a pause is a gap in the recording."""
        self._mic_gen += 1
        self.mic.close()
        rec = self._recorder()
        if rec is not None:
            rec.end_segment()
        self._mic_state, self._mic_reason = "off", reason
        self._clear_error("mic_disconnected")

    # ---- the session's recording (DEC-048)
    def _recorder(self) -> SessionRecorder | None:
        return self.session.recorder if self.session is not None else None

    def _ensure_recorder(self) -> bool:
        """Creates the session's recording file and its row the first time the microphone
        is about to open. One file per session; a pause or a lost microphone continues it."""
        s = self.session
        if s is None:
            return False
        if s.recorder is not None:
            return not s.recorder.closed
        cid = uuid.uuid4().hex
        name = f"{cid}.wav"
        try:
            rec = SessionRecorder(self.paths.clips / name)
        except OSError as exc:
            log.error("recording could not be started: %s", type(exc).__name__)
            self._set_error("clip_write_failed")
            return False
        with self.db.tx():
            self.db.execute("DELETE FROM clip WHERE sid = ?", (s.sid,))  # left by a withdrawn permission
            self.db.execute(
                "INSERT INTO clip(cid, sid, path, created_utc) VALUES (?, ?, ?, ?)",
                (cid, s.sid, name, iso(self.clock.utc_now())),
            )
        s.recorder, s.cid = rec, cid
        self._clear_error("clip_write_failed")
        return True

    def _checkpoint_recording(self) -> None:
        """Writes what a restart would need to seal the file: where it starts and its gaps."""
        s = self.session
        if s is None or s.recorder is None or s.cid is None or s.recorder.closed:
            return
        rec = s.recorder
        try:
            rec.checkpoint()
        except OSError as exc:
            self._recording_failed(exc)
            return
        self.db.execute(
            "UPDATE clip SET start_ms = ?, samples = ?, gaps = ? WHERE cid = ?",
            (s.rel(rec.start_ms) if rec.start_ms is not None else 0, rec.samples, self._gaps_json(rec), s.cid),
        )

    @staticmethod
    def _gaps_json(rec: SessionRecorder) -> str:
        return json.dumps([{"at_ms": g.at // SAMPLES_PER_MS, "duration_ms": g.duration_ms} for g in rec.gaps])

    def _recording_failed(self, exc: Exception) -> None:
        """The disk refused a write. Recording stops and what was written is kept; detection
        is unaffected."""
        log.error("recording write failed: %s", type(exc).__name__)
        rec = self._recorder()
        if rec is not None and not rec.closed:
            try:
                rec.close()
            except OSError:
                rec.closed = True
        self._mic_gen += 1
        self.mic.close()
        self._mic_state, self._mic_reason = "off", "write_failed"
        self._set_error("clip_write_failed")
        self._mark_dirty()

    def _discard_recording(self) -> None:
        """Permission withdrawn: the session's recording is removed at once (FR-24)."""
        s = self.session
        if s is None or s.recorder is None:
            return
        s.recorder.discard()
        if s.cid is not None:
            self.db.execute("DELETE FROM clip WHERE cid = ?", (s.cid,))
        s.recorder, s.cid = None, None

    # ---- audio messages
    def on_audio_start(self, first_ms: int) -> None:
        with self.lock:
            if self._mic_state == "off":
                return
            rec = self._recorder()
            if rec is not None:
                rec.begin_segment(first_ms)
            if self._mic_state == "error":
                self._mic_state, self._mic_reason = "on", None
                self._clear_error("mic_disconnected")
                self._mark_dirty()

    def on_audio(self, pcm) -> None:
        with self.lock:
            rec = self._recorder()
            if self._mic_state == "on" and rec is not None:
                try:
                    rec.push(pcm)
                except OSError as exc:
                    self._recording_failed(exc)

    def on_audio_gap(self, duration_ms: int) -> None:
        with self.lock:
            rec = self._recorder()
            if self._mic_state == "on" and rec is not None:
                rec.mark_gap(int(duration_ms))

    def on_mic_lost(self) -> None:
        """Mic disconnect: a gap, not silence. Detection continues (FR-09)."""
        with self.lock:
            if self._mic_state != "on":
                return
            rec = self._recorder()
            if rec is not None:
                rec.end_segment()
            self._mic_state, self._mic_reason = "error", "disconnected"
            self._set_error("mic_disconnected", "disconnected")
            self._mark_dirty()

    def on_camera_error(self, code: str) -> None:
        """Camera loss is a device error, never a drowsiness sign (FR-08)."""
        with self.lock:
            now = self.clock.now_ms()
            if self.phase == "CALIBRATING":
                self._end_calibration({"ok": False, "valid_ratio": 0.0, "reason": "camera_error"})
                self._cam_error = code
                self._set_error("camera_disconnected", code)
                return
            if self.phase == "CHECKING":
                self._end_check()
                self._cam_error = code
                self._set_error("camera_disconnected", code)
                return
            if self.session is None or self.phase not in ACTIVE_PHASES:
                return
            self._suspend_capture(now, "device")
            self.phase = "DEVICE_ERROR"
            self._cam_error = code
            self._set_error("camera_disconnected", code)
            self._mark_dirty()

    # ================================================================== calibration
    def calibration_prepare(self) -> dict:
        with self.lock:
            if self.phase == "CALIBRATING":
                return self._command_result()
            if self.phase == "CHECKING":
                self._end_check()
            if self.phase != "IDLE":
                raise ApiError(409, "invalid_state")
            try:
                self._open_camera()
            except DeviceError:
                raise ApiError(409, "camera_unavailable")
            self.phase = "CALIBRATING"
            self._calib = None
            self._calib_last = None
            self._sync_preview_image()
            return self._command_result()

    def calibration_start(self) -> dict:
        with self.lock:
            if self.phase != "CALIBRATING":
                raise ApiError(409, "invalid_state")
            if self._calib is None:
                self._calib = Calibrator(self.clock.now_ms())
            return self._command_result()

    def calibration_cancel(self) -> dict:
        with self.lock:
            if self.phase == "CALIBRATING":
                measuring = self._calib is not None
                self._end_calibration(
                    {"ok": False, "valid_ratio": round(self._calib.valid_ratio, 4), "reason": "cancelled"}
                    if measuring and self._calib is not None
                    else None
                )
            return self._command_result()

    def _end_calibration(self, last: dict | None) -> None:
        self._close_camera()
        self._calib = None
        if last is not None:
            self._calib_last = last
        self.phase = "IDLE"
        self._sync_preview_image()
        self._mark_dirty()

    def _finish_calibration(self) -> None:
        assert self._calib is not None
        result = self._calib.result()
        if result.ok and result.baseline is not None:
            b = result.baseline
            self.db.execute(
                "INSERT INTO baseline(device_id, device_name, ear_open, pitch_deg, yaw_deg, valid_ratio, calibrated_utc)"
                " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(device_id) DO UPDATE SET device_name = excluded.device_name,"
                " ear_open = excluded.ear_open, pitch_deg = excluded.pitch_deg, yaw_deg = excluded.yaw_deg,"
                " valid_ratio = excluded.valid_ratio, calibrated_utc = excluded.calibrated_utc",
                (
                    self.camera.device_key(self._setting("camera_id")),
                    self.camera.name,
                    b.ear_open,
                    b.pitch_deg,
                    b.yaw_deg,
                    b.valid_ratio,
                    iso(self.clock.utc_now()),
                ),
            )
        self._end_calibration({"ok": result.ok, "valid_ratio": round(result.valid_ratio, 4), "reason": result.reason})

    def _load_baseline(self) -> Baseline | None:
        row = self.db.one(
            "SELECT * FROM baseline WHERE device_id = ?", (self.camera.device_key(self._setting("camera_id")),)
        )
        if row is None:
            return None
        return Baseline(row["ear_open"], row["pitch_deg"], row["yaw_deg"], row["valid_ratio"])

    # ================================================================== session commands
    def start_session(self, recording: str, external_summary: bool) -> dict:
        if recording not in ("permitted", "denied", "unknown") or not isinstance(external_summary, bool):
            raise ApiError(422, "bad_request")
        with self.lock:
            if self.session is not None:
                # A repeated start is the same session, never a second one (FR-01).
                return self._command_result()
            if self.phase == "CHECKING":
                # The check window keeps watching; from here it shows the session's detector.
                self._end_check()
            if self.phase != "IDLE":
                raise ApiError(409, "invalid_state")
            baseline = self._load_baseline()
            if baseline is None:
                raise ApiError(409, "calibration_required")
            try:
                self._open_camera()
            except DeviceError:
                raise ApiError(409, "camera_unavailable")
            now = self.clock.now_ms()
            utc = self.clock.utc_now()
            sid = uuid.uuid4().hex
            simulated = bool(self.sim_inputs or self.stub_flags["api"] or self.stub_flags["stt"])
            try:
                with self.db.tx():
                    self.db.execute(
                        "INSERT INTO session(sid, start_utc, status, recording, buffer_min, simulated)"
                        " VALUES (?, ?, 'active', ?, 0, ?)",
                        (sid, iso(utc), recording, int(simulated)),
                    )
                    self.db.execute("INSERT INTO interval(sid, begin_ms) VALUES (?, 0)", (sid,))
                    if recording == "permitted":
                        self.db.execute(
                            "INSERT INTO consent(sid, permission, granted_at) VALUES (?, 'recording', ?)", (sid, iso(utc))
                        )
                    if external_summary:
                        self.db.execute(
                            "INSERT INTO consent(sid, permission, granted_at) VALUES (?, 'external_summary', ?)",
                            (sid, iso(utc)),
                        )
            except Exception:
                self._close_camera()
                raise
            self.session = SessionState(
                sid=sid,
                origin_ms=now,
                start_utc=utc,
                recording=recording,
                external_summary=external_summary,
                simulated=simulated,
                interval_begin_ms=now,
            )
            self.detector = Detector(baseline, self._setting("sensitivity"))
            self._face, self._level, self._hold = "ok", "normal", None
            self._notice = None
            self.jobs.overflow_notice = False
            if recording == "permitted":
                self._open_mic()
            else:
                self._mic_state, self._mic_reason = "off", "no_consent"
            self.phase = "MONITORING"
            return self._command_result()

    def session_action(self, sid: str | None, action: str) -> dict:
        with self.lock:
            if self.session is None or (sid is not None and sid != self.session.sid):
                raise ApiError(404, "not_found")
            now = self.clock.now_ms()
            if action == "pause":
                if self.phase not in ACTIVE_PHASES:
                    raise ApiError(409, "invalid_state")
                self._pause(now, "user")
            elif action == "resume":
                if self.phase not in ("PAUSED", "DEVICE_ERROR"):
                    raise ApiError(409, "invalid_state")
                self._resume(now)
            elif action == "stop":
                self._stop_session(now)
            else:
                raise ApiError(422, "bad_request")
            return self._command_result()

    def power_suspend(self) -> dict:
        """System sleep: pause and wait for a manual resume (FR-07)."""
        with self.lock:
            now = self.clock.now_ms()
            if self.phase == "CALIBRATING":
                self._end_calibration(None)
            elif self.phase == "CHECKING":
                self._end_check()
            elif self.session is not None and self.phase in ACTIVE_PHASES:
                self._pause(now, "sleep")
                self._notice = {"code": "paused_by_sleep", "since_utc": iso(self.clock.utc_now())}
            return self._command_result()

    def _suspend_capture(self, now: int, reason: str) -> None:
        """Common part of pause / device error: stop accumulating and release the devices.
        The recording made so far stays on disk; the time until a resume is a gap in it."""
        s = self.session
        assert s is not None
        if self.event is not None:
            self._event_step(now, interrupt=True)
        if s.interval_begin_ms is not None:
            self.db.execute(
                "UPDATE interval SET end_ms = ? WHERE sid = ? AND end_ms IS NULL", (s.rel(now), s.sid)
            )
            s.closed_active_ms += max(0, now - s.interval_begin_ms)
            s.interval_begin_ms = None
        self.db.execute("UPDATE session SET last_alive_ms = ? WHERE sid = ?", (s.rel(now), s.sid))
        self._close_camera()
        self.lcd.set_lids(None)  # nobody is being watched any more
        self.lcd.set_eyes(None)
        self._close_mic("paused")
        self._checkpoint_recording()
        s.pause_reason = reason
        self._face, self._level, self._hold = "ok", "normal", None
        self._mark_dirty()

    def _pause(self, now: int, reason: str) -> None:
        self._suspend_capture(now, reason)
        self.phase = "PAUSED"

    def _resume(self, now: int) -> None:
        """Manual only. A new active interval; the recording continues in the same file with
        the pause recorded as a gap, never bridged with silence."""
        s = self.session
        assert s is not None
        baseline = self._load_baseline()
        if baseline is None:
            raise ApiError(409, "calibration_required")
        try:
            self._open_camera()
        except DeviceError:
            raise ApiError(409, "camera_unavailable")
        self.db.execute("INSERT INTO interval(sid, begin_ms) VALUES (?, ?)", (s.sid, s.rel(now)))
        s.interval_begin_ms = now
        s.pause_reason = None
        self.detector = Detector(baseline, self._setting("sensitivity"))
        if s.recording == "permitted":
            self._open_mic()
        else:
            self._mic_state, self._mic_reason = "off", "no_consent"
        self._notice = None
        self.phase = "MONITORING"
        self._mark_dirty()

    def _stop_session(self, now: int) -> None:
        s = self.session
        if s is None:
            return
        if self.phase in ACTIVE_PHASES:
            self._suspend_capture(now, "user")
        end_abs = now
        with self.db.tx():
            self.db.execute(
                "UPDATE session SET status = 'stopped', end_utc = ?, last_alive_ms = ? WHERE sid = ?",
                (iso(s.utc_at(end_abs)), s.rel(end_abs), s.sid),
            )
        # The whole recording is sealed now, and one job transcribes and summarises it (DEC-048).
        self._seal_recording(s)
        self.session = None
        self.detector = None
        self.phase = "IDLE"
        self._mic_state, self._mic_reason = "off", None
        self._cam_error = None
        self._clear_error("camera_disconnected", "camera_busy", "mic_disconnected")
        self._notice = None
        self._mark_dirty()

    def update_consent(self, recording: str | None = None, external_summary: bool | None = None) -> dict:
        with self.lock:
            s = self.session
            if s is None:
                raise ApiError(409, "invalid_state")
            now_iso = iso(self.clock.utc_now())
            if recording is not None:
                if recording not in ("permitted", "denied", "unknown"):
                    raise ApiError(422, "bad_request")
                was = s.recording
                if was == "permitted" and recording != "permitted":
                    # Revocation is immediate: mic closed and the session's recording removed —
                    # all of it, since it is one file and the permission covered all of it (FR-24).
                    self.db.execute(
                        "UPDATE consent SET revoked_at = ? WHERE sid = ? AND permission = 'recording'"
                        " AND revoked_at IS NULL",
                        (now_iso, s.sid),
                    )
                    self._close_mic("no_consent")
                    self._discard_recording()
                elif was != "permitted" and recording == "permitted":
                    self.db.execute(
                        "INSERT INTO consent(sid, permission, granted_at) VALUES (?, 'recording', ?)", (s.sid, now_iso)
                    )
                    if self.phase in ACTIVE_PHASES:
                        s.recording = recording
                        self._open_mic()
                s.recording = recording
                self.db.execute("UPDATE session SET recording = ? WHERE sid = ?", (recording, s.sid))
            if external_summary is not None:
                if not isinstance(external_summary, bool):
                    raise ApiError(422, "bad_request")
                if external_summary and not s.external_summary:
                    self.db.execute(
                        "INSERT INTO consent(sid, permission, granted_at) VALUES (?, 'external_summary', ?)",
                        (s.sid, now_iso),
                    )
                elif not external_summary and s.external_summary:
                    self.db.execute(
                        "UPDATE consent SET revoked_at = ? WHERE sid = ? AND permission = 'external_summary'"
                        " AND revoked_at IS NULL",
                        (now_iso, s.sid),
                    )
                s.external_summary = external_summary
            return self._command_result()

    # ================================================================== detection
    def on_frame(self, frame: Frame, preview: dict | None = None) -> None:
        with self.lock:
            if self.phase == "CALIBRATING":
                if self._calib is not None:
                    self._calib.feed(frame)
                self._emit_preview(frame, preview)
                return
            if self.phase == "CHECKING":
                det = self.check.detector
                if det is None:
                    return
                if self.activity is not None and not self.sim_inputs:
                    frame = replace(frame, input_idle_ms=self.activity())
                # Dry run: judged exactly like a session, but nothing follows from it —
                # no event, no alert, no push, no audio, nothing written.
                out = det.feed(frame)
                self.check.note(out)
                self._emit_check(frame, preview, out, det, "dry_run")
                return
            if self.session is None or self.detector is None or self.phase not in ACTIVE_PHASES:
                return
            if self.activity is not None and not self.sim_inputs:
                frame = replace(frame, input_idle_ms=self.activity())
            out = self.detector.feed(frame)
            self._last_frame_ms = frame.t_ms
            self._last_evidence = out.drowsy_evidence
            # The expression LCD follows the user's eyes (DEC-047, DEC-049): a step per eye,
            # and only when the lids were really observed in this frame.
            self.lcd.set_lids(None if out.lids is None else out.lids == "closed")
            self.lcd.set_eyes(out.eyes)
            if self.check.watching:
                self.check.note(out)
                self._emit_check(frame, preview, out, self.detector, "session")
            self._apply_detection(out, frame.t_ms)

    def _emit_preview(self, frame: Frame, preview: dict | None) -> None:
        if preview is None or frame.t_ms - self._last_preview_ms < 1000 // config.PREVIEW_FPS:
            return
        self._last_preview_ms = frame.t_ms
        base = self._load_baseline() if self._calib is None else None
        payload = dict(preview)
        payload["r"] = round(base.ratio(frame.ear), 3) if (base and frame.valid and frame.ear) else None
        self._send_preview(payload)

    def _send_preview(self, payload: dict) -> None:
        for fn in self._listeners:
            try:
                fn("preview", payload)
            except Exception:
                log.exception("listener failed")

    # ================================================================== detection check
    def check_start(self) -> dict:
        """Open the stream for the check window. During a session it only watches; with no
        session it opens the camera for a dry run that records and sends nothing."""
        with self.lock:
            if self.phase in ACTIVE_PHASES or self.phase == "CHECKING":
                self.check.watch()
                self._sync_preview_image()
                return self._command_result()
            if self.phase != "IDLE" or self.session is not None:
                raise ApiError(409, "invalid_state")
            baseline = self._load_baseline()
            if baseline is None:
                raise ApiError(409, "calibration_required")
            # Watching first: the camera reads this when it opens, to know an image is wanted.
            self.check.watch()
            try:
                self._open_camera()
            except DeviceError:
                self.check.unwatch()
                self._sync_preview_image()
                raise ApiError(409, "camera_unavailable")
            self.check.begin(baseline, self._setting("sensitivity"), self.clock.now_ms())
            self.phase = "CHECKING"
            return self._command_result()

    def check_stop(self) -> dict:
        with self.lock:
            self.check.unwatch()
            if self.phase == "CHECKING":
                self._end_check()
            self._sync_preview_image()
            return self._command_result()

    def _end_check(self) -> None:
        """Ends a dry run only. A session is never touched from here."""
        self._close_camera()
        self.check.end()
        self.phase = "IDLE"
        self._mark_dirty()

    def _emit_check(self, frame: Frame, preview: dict | None, out: DetectorOutput, det: Detector, mode: str) -> None:
        payload = self.check.payload(frame, preview, out, det, mode)
        if payload is not None:
            self._send_preview(payload)

    def _apply_detection(self, out: DetectorOutput, now: int) -> None:
        if out.face != self._face or out.level != self._level or out.hold != self._hold:
            self._face, self._level, self._hold = out.face, out.level, out.hold
            self._mark_dirty()
        if out.confirmed and self.event is None and self.phase == "MONITORING":
            self._open_event(out.confirmed, now, out.onset_ms)
            return
        if self.event is not None:
            self._event_step(now, awake=out.awake_estimated, evidence=out.drowsy_evidence)

    def _open_event(self, reason: str, now: int, onset: int | None = None) -> None:
        s = self.session
        assert s is not None and self.detector is not None
        eid = uuid.uuid4().hex
        # The signs had been going on for a minute or more when they were confirmed: that
        # stretch belongs to the dozed range marked in the note (DEC-048). The detector says
        # when it began (DEC-054); without that, the time the rule takes is assumed.
        began = onset if onset is not None else now - config.SLEEP_CONFIRM_MS
        # One transaction creates the open event with its monotonic time (FR-14).
        with self.db.tx():
            self.db.execute(
                "INSERT INTO event(eid, sid, detected_ms, reason, onset_ms) VALUES (?, ?, ?, ?, ?)",
                (eid, s.sid, s.rel(now), reason, max(0, min(s.rel(now), s.rel(began)))),
            )
        self.event = OpenEvent(eid, now, reason, AlertPlan(eid, now))
        self.lcd.set_alert(True)
        self.detector.open_event()
        s.event_count += 1
        self.phase = "ALERTING"
        self._mark_dirty()
        self._event_step(now, evidence=True)

    def _event_step(
        self,
        now: int,
        *,
        interrupt: bool = False,
        ack: str | None = None,
        awake: bool = False,
        evidence: bool = False,
    ) -> None:
        """Resolve everything due for the open event in priority order."""
        ev = self.event
        if ev is None:
            return
        if interrupt:
            # Stop / pause: the event ends here, marked as interrupted.
            self._close_event(now, "interrupted")
        elif ack == "awake":
            self._close_event(now, "direct")
        elif ack == "false_alarm":
            # Not a dozed range: it is left out of the note's marks (the recording is kept).
            self._close_event(now, "false_alarm")
        elif awake:
            self._close_event(now, "estimated")
        elif ev.plan.timed_out(now):
            # +60 s without a reaction: alert dismissed, PAUSED, break advised (FR-21).
            end = ev.detected_ms + config.NO_RESPONSE_MS
            self._close_event(end, None)
            self._pause(now, "no_response")
            self._notice = {"code": "rest_recommended", "since_utc": iso(self.clock.utc_now())}
        else:
            for stage in ev.plan.step(now, evidence):
                self._run_stage(ev, stage, now)

    def _run_stage(self, ev: OpenEvent, stage: str, now: int) -> None:
        s = self.session
        assert s is not None
        if stage == "pc":
            # Independent of the mobile request: shown even with no network (FR-19).
            ev.plan.mark("pc", "shown")
            self._record_alert(ev.eid, stage, s.rel(now), "shown")
        else:
            ev.plan.mark(stage, "requested")
            self._record_alert(ev.eid, stage, s.rel(now), "requested")
            message = ALERT_MESSAGE if stage == "mobile_1" else ALERT_MESSAGE_REPEAT
            if self._io is None:
                self._on_push_result(ev.eid, stage, self.push.send(message))
            else:
                # Never wait for the provider: the PC timer keeps running.
                self._io.submit(self._send_push, ev.eid, stage, message)
        self._mark_dirty()

    def _send_push(self, eid: str, stage: str, message: str) -> None:
        try:
            result = self.push.send(message)
        except Exception:
            result = PushResult(False, "network")
        self.post(("push_result", eid, stage, result))

    def _record_alert(self, eid: str, stage: str, attempted_ms: int | None, status: str) -> None:
        self.db.execute(
            "INSERT INTO alert(eid, stage, attempted_ms, provider_status) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(eid, stage) DO NOTHING",
            (eid, stage, attempted_ms, status),
        )

    def _on_push_result(self, eid: str, stage: str, result: PushResult) -> None:
        with self.lock:
            self.db.execute(
                "UPDATE alert SET provider_status = ? WHERE eid = ? AND stage = ?",
                (result.provider_status, eid, stage),
            )
            if self.event is not None and self.event.eid == eid:
                self.event.plan.mark(stage, "requested" if result.ok else "request_failed")
            self._note_push_outcome(result)
            self._mark_dirty()

    def _note_push_outcome(self, result: PushResult) -> None:
        if result.ok:
            self._clear_error("push_request_failed", "push_auth", "push_not_configured")
        elif result.provider_status == "not_configured":
            self._set_error("push_not_configured")
        elif result.auth_error:
            self._set_error("push_auth", result.provider_status)
        else:
            self._set_error("push_request_failed", result.provider_status)

    def _close_event(self, closed_abs: int, reaction: str | None) -> None:
        ev = self.event
        s = self.session
        assert ev is not None and s is not None and self.detector is not None
        self.event = None
        self.lcd.set_alert(False)
        with self.db.tx():
            for stage in ev.plan.cancel_remaining():
                self._record_alert(ev.eid, stage, None, "cancelled")
            for stage in STAGES:
                if ev.plan.status[stage] in ("held", "skipped"):
                    self._record_alert(ev.eid, stage, None, "skipped")
            # reaction NULL = no confirmed reaction; the awake time stays NULL, never 0.
            self.db.execute(
                "UPDATE event SET closed_ms = ?, reaction = ? WHERE eid = ?", (s.rel(closed_abs), reaction, ev.eid)
            )
        self.detector.close_event(closed_abs, reason=ev.reason, false_alarm=reaction == "false_alarm")
        self.phase = "MONITORING"
        self._mark_dirty()

    def ack(self, eid: str, reason: str, command_id: str) -> dict:
        if reason not in ("awake", "false_alarm", "stop") or not command_id or len(command_id) > 80:
            raise ApiError(422, "bad_request")
        with self.lock:
            if self.db.one("SELECT 1 FROM command WHERE command_id = ?", (command_id,)) is not None:
                return self._build_snapshot()  # duplicate command: the earlier result stands
            row = self.db.one("SELECT sid FROM event WHERE eid = ?", (eid,))
            if row is None or self.session is None or row["sid"] != self.session.sid:
                raise ApiError(404, "not_found")
            result = "already_closed"
            if self.event is not None and self.event.eid == eid:
                now = self.clock.now_ms()
                if reason == "stop":
                    self._pause(now, "user")
                else:
                    self._event_step(now, ack=reason)
                result = reason
            self.db.execute("INSERT INTO command(command_id, eid, result) VALUES (?, ?, ?)", (command_id, eid, result))
            return self._command_result()

    # ================================================================== recording
    def _seal_recording(self, s: SessionState) -> None:
        """Session stopped: close the file and have it sealed off the lock. The job that
        transcribes and summarises the session is queued when the sealed file is back."""
        rec, cid = s.recorder, s.cid
        s.recorder = None
        if rec is None or cid is None:
            return
        samples = rec.samples
        start_rel = s.rel(rec.start_ms) if rec.start_ms is not None else 0
        gaps = self._gaps_json(rec)
        try:
            rec.close()
        except OSError as exc:
            log.error("recording could not be closed: %s", type(exc).__name__)
            rec.closed = True
        if samples == 0:
            # Permission, but no sound ever arrived: there is nothing to keep.
            rec.discard()
            self.db.execute("DELETE FROM clip WHERE cid = ?", (cid,))
            return
        self.db.execute("UPDATE clip SET start_ms = ?, samples = ?, gaps = ? WHERE cid = ?", (start_rel, samples, gaps, cid))
        if self._io is None:
            self._seal_file(s.sid, cid, rec.part, rec.final)
        else:
            self._io.submit(self._seal_file, s.sid, cid, rec.part, rec.final)

    def _seal_file(self, sid: str, cid: str, part: Any, final: Any) -> None:
        try:
            sha, size, samples = seal_part(part, final)
        except OSError as exc:
            log.error("recording could not be sealed: %s", type(exc).__name__)
            self.post(("sealed", sid, cid, None, 0, 0))
        else:
            self.post(("sealed", sid, cid, sha, size, samples))
        if self._io is None:
            self.pump()

    def _on_sealed(self, sid: str, cid: str, sha: str | None, size: int, samples: int) -> None:
        with self.lock:
            if sha is None:
                # Recording failure is reported; detection is unaffected.
                self._set_error("clip_write_failed")
                return
            self._clear_error("clip_write_failed")
            row = self.db.one(
                "SELECT c.path, s.deleting FROM clip c JOIN session s ON s.sid = c.sid WHERE c.cid = ?", (cid,)
            )
            if row is None or row["deleting"]:  # deleted while the file was being sealed
                try:
                    (self.paths.clips / f"{cid}.wav").unlink(missing_ok=True)
                except OSError:
                    pass
                return
            self.db.execute(
                "UPDATE clip SET sealed = 1, sha256 = ?, bytes = ?, samples = ? WHERE cid = ?", (sha, size, samples, cid)
            )
            self.storage.view(self.clock.now_ms(), force=True)
            self.jobs.enqueue(sid)
            self._mark_dirty()

    # ================================================================== time
    def tick(self) -> None:
        with self.lock:
            now = self.clock.now_ms()
            if self.phase == "CALIBRATING" and self._calib is not None:
                if self._calib.done(now):
                    self._finish_calibration()
                else:
                    self._mark_dirty_throttled(now, 250)
            if self.phase == "CHECKING":
                if self.check.expired(now):
                    self._end_check()
                elif self.check.detector is not None:
                    self.check.detector.tick(now)
            s = self.session
            if s is not None and self.detector is not None and self.phase in ACTIVE_PHASES:
                out = self.detector.tick(now)
                fresh = self._last_frame_ms is not None and (now - self._last_frame_ms) <= config.MAX_FRAME_GAP_MS
                out.drowsy_evidence = bool(self._last_evidence and fresh)
                if not fresh:
                    # No frame for a while is unobserved time: the LCD must not keep showing
                    # the lids of the last frame, closed or open.
                    self.lcd.set_lids(None)
                    self.lcd.set_eyes(None)
                self._apply_detection(out, now)
                if self.session is not None and now - s.last_persist_ms >= PERSIST_EVERY_MS:
                    s.last_persist_ms = now
                    self.db.execute("UPDATE session SET last_alive_ms = ? WHERE sid = ?", (s.rel(now), s.sid))
                    self._checkpoint_recording()
                    if self._mic_state == "on":
                        block = self.storage.check_write(0)
                        if block is not None:
                            # Preservation stops, detection continues; what is recorded is kept (FR-33).
                            self._close_mic("storage_blocked")
                            self._set_error("storage_blocked", block)
                            # The snapshot reads a view of the storage that is up to 10 s old
                            # and would take the error back until it is refreshed.
                            self.storage.view(now, force=True)
            self.jobs.tick(now)
            if now - self._last_maint_ms >= 10_000:
                self._last_maint_ms = now
                self.storage.retry_pending_deletes()
                self.storage.view(now, force=True)
            if now - self._last_publish_ms >= int(config.HEARTBEAT_S * 1000):
                self._mark_dirty()  # heartbeat: also refreshes active time for listeners
            self._flush()

    def _mark_dirty_throttled(self, now: int, every_ms: int) -> None:
        if now - self._last_publish_ms >= every_ms:
            self._mark_dirty()

    # ================================================================== mobile test (FR-17)
    def mobile_test(self) -> dict:
        test_id = uuid.uuid4().hex
        sent = self.clock.utc_now()
        result = self.push.send(TEST_MESSAGE)  # outside the lock: may take up to the timeout
        with self.lock:
            simulated = self.build == "dev" and self.stub_flags["api"]
            self.db.execute(
                "INSERT INTO mobile_test(test_id, sent_utc, request_ok, provider_status, request_id, simulated)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (test_id, iso(sent), int(result.ok), result.provider_status, result.request_id, int(simulated)),
            )
            # "Request accepted" is all this proves. Display and vibration need a human observation.
            self.db.set_setting("mobile_check", "request_ok" if result.ok else "request_failed")
            self._note_push_outcome(result)
            self._mark_dirty()
            self._flush()
        return {
            "test_id": test_id,
            "sent_utc": iso(sent),
            "request_ok": result.ok,
            "provider_status": result.provider_status,
            "request_id": result.request_id,
        }

    def mobile_observe(self, obs: dict) -> dict:
        test_id, eid = obs.get("test_id"), obs.get("eid")
        if bool(test_id) == bool(eid):
            raise ApiError(422, "bad_request", "exactly one of test_id / eid")
        if obs.get("displayed_on") not in ("watch", "iphone", "both", "none"):
            raise ApiError(422, "bad_request")
        for key in ("vibration", "iphone_locked", "focus_mode"):
            if not isinstance(obs.get(key), bool):
                raise ApiError(422, "bad_request")
        model = str(obs.get("device_model") or "").strip()[:80]
        if not model:
            raise ApiError(422, "bad_request", "device_model")
        watch_worn = obs.get("watch_worn")
        if watch_worn is not None and not isinstance(watch_worn, bool):
            raise ApiError(422, "bad_request")
        with self.lock:
            if test_id:
                row = self.db.one("SELECT simulated FROM mobile_test WHERE test_id = ?", (test_id,))
                kind = "button_test"
            else:
                row = self.db.one(
                    "SELECT s.simulated FROM event e JOIN session s ON s.sid = e.sid WHERE e.eid = ?", (eid,)
                )
                kind = "real_detection"
            if row is None:
                raise ApiError(404, "not_found")
            if row["simulated"]:
                # A simulated run can never produce real-device evidence (FR-36).
                raise ApiError(409, "simulated_evidence")
            self.db.execute(
                "INSERT INTO observation(kind, test_id, eid, recorded_utc, displayed_on, vibration, device_model,"
                " iphone_locked, watch_worn, focus_mode, memo) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    kind,
                    test_id,
                    eid,
                    iso(self.clock.utc_now()),
                    obs["displayed_on"],
                    int(obs["vibration"]),
                    model,
                    int(obs["iphone_locked"]),
                    None if watch_worn is None else int(watch_worn),
                    int(obs["focus_mode"]),
                    str(obs.get("memo") or "")[:500] or None,
                ),
            )
            if obs["displayed_on"] == "none":
                check = "observed_not_received"
            elif not obs["vibration"]:
                check = "observed_no_vibration"  # received without vibration is a failure (FR-16)
            else:
                check = "observed_ok"
            self.db.set_setting("mobile_check", check)
            self._mark_dirty()
            self._flush()
        return {"ok": True}

    # ================================================================== data
    def complete_onboarding(self) -> dict:
        with self.lock:
            self.db.set_setting("onboarded", True)
            return self._command_result()

    def mark_seen(self, sid: str) -> dict:
        with self.lock:
            self.db.execute("UPDATE session SET seen = 1 WHERE sid = ?", (sid,))
            self._mark_dirty()
            self._flush()
        return {"ok": True}

    def retry_job(self, jid: str) -> dict:
        with self.lock:
            view = self.jobs.retry(jid)
            self._flush()
            return view

    def delete(self, scope: str, ident: str | None = None) -> dict:
        with self.lock:
            if scope == "note":
                # The session's recording, transcript and note go; its history record stays (DEC-022).
                if self.db.one("SELECT 1 FROM session WHERE sid = ?", (ident,)) is None:
                    raise ApiError(404, "not_found")
                if self.session is not None and self.session.sid == ident:
                    raise ApiError(409, "invalid_state")
                pending = self.storage.purge_materials([ident], self.jobs)  # type: ignore[list-item]
            elif scope == "session":
                if self.db.one("SELECT 1 FROM session WHERE sid = ?", (ident,)) is None:
                    raise ApiError(404, "not_found")
                if self.session is not None and self.session.sid == ident:
                    raise ApiError(409, "invalid_state")
                pending = self.storage.delete_session(ident, self.jobs)  # type: ignore[arg-type]
            elif scope == "all":
                if self.session is not None:
                    raise ApiError(409, "invalid_state")
                pending = self.storage.delete_all(self.jobs)
                self._errors.pop("crash_recovered", None)
                self._notice = None
            else:
                raise ApiError(422, "bad_request")
            self._mark_dirty()
            self._flush()
            return {"accepted": True, "pending_files": pending}

    def dismiss_error(self, code: str) -> dict:
        """The user has read a report of something already over (DEC-057): take it off the error
        list, together with the notice that says the same thing. A problem that still stands is
        not removed by being read — it is refused here, and goes when the problem goes."""
        if code not in ACKNOWLEDGED_BY_READING:
            raise ApiError(409, "invalid_state")
        with self.lock:
            self._clear_error(code)
            if code == "crash_recovered" and self._notice and self._notice["code"] == "recovered_from_crash":
                self._notice = None
                self._mark_dirty()
            self._flush()
        return {"ok": True}
