"""FR-36 — test inputs and fault injection. DEV BUILD ONLY.

This module is imported only when REFOCUS_BUILD=dev. A release build never imports it and
exposes no /dev routes. Simulated runs are stored in a separate data directory, are tagged
`simulated`, and can never be recorded as real-device evidence.
"""

from __future__ import annotations

import math
import threading
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import Body, FastAPI

from . import config
from .alerts import StubPushClient
from .clock import Clock
from .detection import Frame
from .errors import ApiError
from .orchestrator import Orchestrator
from .sources import Post

SCENARIOS = ("awake", "eyes_closed", "face_lost", "nod_pattern", "writing", "looking_down")
SIM_EAR_OPEN = 0.30
SIM_EAR_CLOSED = 0.07


def _ellipse(cx: float, cy: float, rx: float, ry: float, n: int) -> list[float]:
    pts: list[float] = []
    for i in range(n):
        a = 2 * math.pi * i / n
        pts += [round(cx + rx * math.cos(a), 4), round(cy + ry * math.sin(a), 4)]
    return pts


def sim_preview(ear: float | None, pitch: float) -> dict:
    """A schematic face so S03 has something honest to draw: clearly synthetic."""
    if ear is None:
        return {"valid": False, "reason": "no_face", "points": [], "eyes": [[0, 16], [16, 32]], "r": None, "ear": None, "pitch_deg": None, "yaw_deg": None}
    dy = pitch / 300.0
    lid = 0.012 + 0.05 * max(0.0, ear)
    points = (
        _ellipse(0.40, 0.44 + dy, 0.055, lid, 16)
        + _ellipse(0.60, 0.44 + dy, 0.055, lid, 16)
        + _ellipse(0.50, 0.50 + dy, 0.21, 0.29, 36)
        + _ellipse(0.50, 0.66 + dy, 0.07, 0.022, 20)
    )
    return {"valid": True, "reason": None, "points": points, "eyes": [[0, 16], [16, 32]], "r": None, "ear": round(ear, 4), "pitch_deg": round(pitch, 1), "yaw_deg": 0.0}


def sim_image(ear: float | None, pitch: float) -> str:
    """A flat drawing of the same schematic face, so the on-screen image path (encode ->
    stream -> window) can be exercised without a real camera. Clearly synthetic."""
    import cv2
    import numpy as np

    from .devices import encode_preview_image

    w, h = config.CAMERA_WIDTH, config.CAMERA_HEIGHT
    img = np.full((h, w, 3), (72, 58, 52), dtype=np.uint8)
    if ear is not None:
        dy = pitch / 300.0
        lid = 0.012 + 0.05 * max(0.0, ear)

        def at(x: float, y: float) -> tuple[int, int]:
            return int(round(x * w)), int(round(y * h))

        def axes(rx: float, ry: float) -> tuple[int, int]:
            return max(1, int(round(rx * w))), max(1, int(round(ry * h)))

        cv2.ellipse(img, at(0.50, 0.50 + dy), axes(0.21, 0.29), 0, 0, 360, (150, 170, 200), -1)
        for cx in (0.40, 0.60):
            cv2.ellipse(img, at(cx, 0.44 + dy), axes(0.055, lid), 0, 0, 360, (245, 245, 245), -1)
        cv2.ellipse(img, at(0.50, 0.66 + dy), axes(0.07, 0.022), 0, 0, 360, (110, 110, 170), -1)
    return encode_preview_image(img)


class SimCamera:
    """Feeds synthetic features at 15 fps according to the selected scenario."""

    name: str | None = "시뮬레이션 카메라"

    def __init__(self, clock: Clock) -> None:
        self.preview_image = False
        self._clock = clock
        self.scenario = "awake"
        self._scenario_since = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._open = False

    def device_key(self, device_id: str | None) -> str:
        return "sim-camera"

    @property
    def is_open(self) -> bool:
        return self._open

    def set_scenario(self, name: str) -> None:
        self.scenario = name
        self._scenario_since = time.monotonic()

    def _features(self) -> tuple[float | None, float]:
        t = time.monotonic() - self._scenario_since
        if self.scenario == "eyes_closed":
            return SIM_EAR_CLOSED, 4.0
        if self.scenario == "face_lost":
            return None, 0.0
        if self.scenario == "writing":
            return SIM_EAR_OPEN, 25.0  # head down, eyes open: must never confirm (FR-12)
        if self.scenario == "looking_down":
            return 0.006, 17.0  # head down, lids hidden from the camera (measured: EAR ~0.018)
        if self.scenario == "nod_pattern":
            # Nodding off: eyes close with the head up, the head sinks, then jerks back.
            # Since DEC-054 this is never confirmed: the eyes are seen open in every cycle.
            phase = t % 1.8
            if phase < 0.9:
                return SIM_EAR_CLOSED, 2.0
            if phase < 1.2:
                return SIM_EAR_CLOSED, 22.0
            return SIM_EAR_OPEN, 2.0
        blink = (t % 4.0) < 0.13  # a natural 0.13 s blink every 4 s
        return (SIM_EAR_CLOSED if blink else SIM_EAR_OPEN), 0.0

    def open(self, device_id: str | None, post: Post, gen: int) -> None:
        self.close()
        self._stop = threading.Event()
        self._open = True
        stop = self._stop

        def run() -> None:
            period = 1.0 / config.CAMERA_FPS
            while not stop.is_set():
                t_ms = self._clock.now_ms()
                ear, pitch = self._features()
                if ear is None:
                    frame = Frame.invalid(t_ms, "no_face")
                else:
                    frame = Frame(t_ms=t_ms, valid=True, ear=ear, pitch_deg=pitch, yaw_deg=0.0)
                preview = sim_preview(ear, pitch)
                if self.preview_image:
                    preview["image"] = sim_image(ear, pitch)
                post(("frame", gen, frame, preview))
                stop.wait(period)

        self._thread = threading.Thread(target=run, name="refocus-sim-cam", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._open = False
        self._stop.set()
        if self._thread is not None:
            self._thread.join(1.0)
            self._thread = None


class SimMic:
    """Feeds a test recording (or a quiet synthetic tone) at real-time rate."""

    name: str | None = "시뮬레이션 마이크"

    def __init__(self, clock: Clock, fixture: Path | None) -> None:
        self._clock = clock
        self._fixture = fixture
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._open = False

    @property
    def is_open(self) -> bool:
        return self._open

    @property
    def has_speech_fixture(self) -> bool:
        return self._fixture is not None and self._fixture.is_file()

    def _load(self) -> np.ndarray:
        if self.has_speech_fixture:
            with wave.open(str(self._fixture), "rb") as w:
                if w.getframerate() == config.SAMPLE_RATE and w.getnchannels() == 1 and w.getsampwidth() == 2:
                    return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).copy()
        t = np.arange(config.SAMPLE_RATE * 4) / config.SAMPLE_RATE
        tone = 0.05 * np.sin(2 * np.pi * 220 * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 0.5 * t))
        return (tone * 32767).astype(np.int16)

    def open(self, device_id: str | None, post: Post, gen: int) -> None:
        self.close()
        self._stop = threading.Event()
        self._open = True
        stop = self._stop
        source = self._load()
        block = config.SAMPLE_RATE // 10

        def run() -> None:
            pos = 0
            sent = 0
            start_wall = time.monotonic()
            post(("audio_start", gen, self._clock.now_ms()))
            while not stop.is_set():
                due = int((time.monotonic() - start_wall) * config.SAMPLE_RATE)
                while sent + block <= due and not stop.is_set():
                    idx = (pos + np.arange(block)) % source.size
                    post(("audio", gen, source[idx].astype(np.int16)))
                    pos = (pos + block) % source.size
                    sent += block
                stop.wait(0.02)

        self._thread = threading.Thread(target=run, name="refocus-sim-mic", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._open = False
        self._stop.set()
        if self._thread is not None:
            self._thread.join(1.0)
            self._thread = None


class SimToolkit:
    def list_devices(self) -> dict:
        return {
            "cameras": [{"id": "sim", "name": SimCamera.name, "is_default": True}],
            "mics": [{"id": "sim", "name": SimMic.name, "is_default": True}],
        }

    def probe_camera(self, device_id: str | None) -> dict:
        return {"ok": True, "name": SimCamera.name, "opened": True, "first_frame": True,
                "width": config.CAMERA_WIDTH, "height": config.CAMERA_HEIGHT, "fps": float(config.CAMERA_FPS), "error": None}

    def probe_mic(self, device_id: str | None) -> dict:
        return {"ok": True, "name": SimMic.name, "native_rate": config.SAMPLE_RATE, "peak_dbfs": -26.0, "error": None}


class DevTools:
    def __init__(self, orch: Orchestrator, clock: Clock, fixture: Path | None, stt_mode: str = "auto") -> None:
        self.orch = orch
        self.clock = clock
        self._real = {"camera": orch.camera, "mic": orch.mic, "push": orch.push, "toolkit": orch.toolkit}
        self.sim_camera = SimCamera(clock)
        self.sim_mic = SimMic(clock, fixture)
        self.stub_push = StubPushClient()
        self.sim_toolkit = SimToolkit()
        self.flags = {"sim_camera": False, "sim_mic": False, "api_stub": False}
        self.stt_mode = stt_mode  # auto | stub | real
        # Network is blocked by default in a dev build: external calls are stubbed.
        self.configure({"api_stub": True})

    def status(self) -> dict:
        return {"enabled": True, **self.flags, "scenario": self.sim_camera.scenario}

    def configure(self, patch: dict) -> dict:
        orch = self.orch
        with orch.lock:
            if orch.phase != "IDLE":
                raise ApiError(409, "invalid_state")
            for key in ("sim_camera", "sim_mic", "api_stub"):
                if key in patch:
                    if not isinstance(patch[key], bool):
                        raise ApiError(422, "bad_request")
                    self.flags[key] = patch[key]
            if patch.get("stt") in ("auto", "stub", "real"):
                self.stt_mode = patch["stt"]
            orch.camera = self.sim_camera if self.flags["sim_camera"] else self._real["camera"]
            orch.mic = self.sim_mic if self.flags["sim_mic"] else self._real["mic"]
            orch.toolkit = self.sim_toolkit if (self.flags["sim_camera"] and self.flags["sim_mic"]) else self._real["toolkit"]
            orch.push = self.stub_push if self.flags["api_stub"] else self._real["push"]
            orch.sim_inputs = self.flags["sim_camera"] or self.flags["sim_mic"]
            orch.stub_flags["api"] = self.flags["api_stub"]
            if self.stt_mode == "auto":
                # A synthetic tone has no speech to transcribe; a real test recording does.
                orch.stub_flags["stt"] = self.flags["sim_mic"] and not self.sim_mic.has_speech_fixture
            else:
                orch.stub_flags["stt"] = self.stt_mode == "stub"
            orch._mark_dirty()
            orch._flush()
        return self.status()

    def scenario(self, name: str) -> dict:
        if name not in SCENARIOS:
            raise ApiError(422, "bad_request")
        self.sim_camera.set_scenario(name)
        return self.status()


def install(app: FastAPI, tools: DevTools) -> None:
    @app.get("/dev/status")
    def dev_status() -> dict:
        return tools.status()

    @app.post("/dev/configure")
    def dev_configure(body: dict = Body(...)) -> dict:
        return tools.configure(body)

    @app.post("/dev/scenario")
    def dev_scenario(body: dict = Body(...)) -> dict:
        return tools.scenario(str(body.get("scenario")))
