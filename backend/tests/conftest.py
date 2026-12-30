"""Shared test rig: fake clock, synthetic features, sample-index audio, stub externals.
Nothing here touches a real device, the network or the OS credential store (FR-36)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from refocus import config
from refocus.alerts import StubPushClient
from refocus.clock import FakeClock, iso
from refocus.config import Paths
from refocus.db import Database
from refocus.detection import Frame
from refocus.keystore import MemoryStore
from refocus.orchestrator import Orchestrator
from refocus.sources import NullCamera, NullMic
from refocus.worker import InlineExecutor

EAR_OPEN = 0.30
EAR_CLOSED = 0.06  # r = 0.2
# Eyes shut for this long, in the rig's 50 ms frames, is confirmed on its last frame
# (DEC-054): the first closed frame starts the minute, each later one adds 50 ms to it.
DOZE_MS = config.SLEEP_CONFIRM_MS + 50


def counter_pcm(start: int, n: int) -> np.ndarray:
    """PCM whose value encodes the absolute sample index (mod 30000)."""
    return ((np.arange(start, start + n, dtype=np.int64)) % 30000).astype(np.int16)


class Rig:
    def __init__(self, tmp_path: Path, build: str = "release") -> None:
        self.clock = FakeClock()
        self.paths = Paths(tmp_path / "data", tmp_path / "models")
        self.paths.ensure()
        self.db = Database(self.paths.db)
        self.secrets = MemoryStore()
        self.camera = NullCamera()
        self.mic = NullMic()
        self.push = StubPushClient()
        self.executor = InlineExecutor()
        self.orch = self._make(build)
        self.sent_samples = 0
        self.idle_ms: int | None = None  # what the fake "time since last input" reports
        self.orch.activity = lambda: self.idle_ms
        self.snapshots: list[dict] = []
        self.orch.add_listener(lambda kind, payload: self.snapshots.append(payload) if kind == "snapshot" else None)

    def _make(self, build: str = "release") -> Orchestrator:
        return Orchestrator(
            db=self.db,
            clock=self.clock,
            paths=self.paths,
            secrets=self.secrets,
            camera=self.camera,
            mic=self.mic,
            push=self.push,
            executor=self.executor,
            build=build,
            sync_io=True,
        )

    # -- setup helpers ---------------------------------------------------------------
    def calibrate(self, ear_open: float = EAR_OPEN) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO baseline(device_id, device_name, ear_open, pitch_deg, yaw_deg, valid_ratio,"
            " calibrated_utc) VALUES ('default', 'test-camera', ?, 0, 0, 1.0, ?)",
            (ear_open, iso(self.clock.utc_now())),
        )

    def start(self, recording: str = "permitted", external: bool = False) -> dict:
        self.started_with = (recording, external)
        snap = self.orch.start_session(recording, external)
        if recording == "permitted" and self.mic.is_open:
            self.begin_audio()
        return snap

    def stop(self) -> dict:
        """End the session: the recording is sealed and its one job is queued (DEC-048).
        A few loop passes follow, as they would within a fraction of a second in the running
        backend: dispatch the job, take the transcript, take the summary."""
        snap = self.orch.session_action(None, "stop")
        for _ in range(4):
            self.orch.tick()
        return snap

    def resume(self) -> dict:
        snap = self.orch.session_action(None, "resume")
        if self.mic.is_open:
            self.orch.on_audio_start(self.clock.now_ms())  # the counter keeps running: one file
        return snap

    def doze(self, answer: str | None = "awake", closed_ms: int = DOZE_MS) -> str:
        """Eyes shut until the event is confirmed, then the user's answer (None: none yet)."""
        self.close_eyes(closed_ms)
        assert self.orch.event is not None, "no event was confirmed"
        eid = self.orch.event.eid
        if answer is not None:
            self.orch.ack(eid, answer, f"cmd-{eid}")
        return eid

    def record_session(self, ms: int = 6_000, doze: bool = True) -> str:
        """A whole recorded session, start to stop, with one dozed range in it. Uses the
        permissions of the last start(); starts a session when none is running."""
        if self.orch.session is None:
            self.start(*getattr(self, "started_with", ("permitted", False)))
        sid = self.orch.session.sid
        self.run(ms // 2, step=200)
        if doze:
            self.doze()
        self.run(ms - ms // 2, step=200)
        self.stop()
        return sid

    def crash(self) -> None:
        """The backend dies: nothing is sealed or closed in an orderly way. The recording's
        file handle is released, as the OS does for a dead process."""
        rec = self.orch.session.recorder if self.orch.session is not None else None
        if rec is not None and not rec.closed:
            rec._f.close()
            rec.closed = True

    def begin_audio(self) -> None:
        self.sent_samples = 0
        self.orch.on_audio_start(self.clock.now_ms())

    # -- time ------------------------------------------------------------------------
    def run(
        self,
        ms: int,
        ear: float | None = EAR_OPEN,
        pitch: float = 0.0,
        yaw: float = 0.0,
        audio: bool = True,
        frames: bool = True,
        step: int = 50,
        idle: int | None = None,
        turned: bool = False,
    ) -> None:
        """Advance fake time. `ear=None` means no face in view; `turned` = face turned far
        to the side; `idle` = ms since the last keyboard / mouse input."""
        left = ms
        while left > 0:
            dt = min(step, left)
            left -= dt
            self.clock.advance(dt)
            if audio and self.mic.is_open:
                n = dt * 16
                self.orch.on_audio(counter_pcm(self.sent_samples, n))
                self.sent_samples += n
            if frames:
                t = self.clock.now_ms()
                if turned:
                    frame = Frame.invalid(t, "turned")
                elif ear is None:
                    frame = Frame.invalid(t)
                else:
                    frame = Frame(t_ms=t, valid=True, ear=ear, pitch_deg=pitch, yaw_deg=yaw)
                if idle is not None:
                    self.idle_ms = idle
                self.orch.on_frame(frame)
            self.orch.tick()

    def close_eyes(self, ms: int, **kw) -> None:
        self.run(ms, ear=EAR_CLOSED, **kw)

    # -- queries ---------------------------------------------------------------------
    @property
    def phase(self) -> str:
        return self.orch.phase

    def events(self) -> list:
        return self.db.all("SELECT * FROM event ORDER BY detected_ms")

    def clips(self) -> list:
        return self.db.all("SELECT * FROM clip ORDER BY created_utc, rowid")

    def clip(self, sid: str):
        return self.db.one("SELECT * FROM clip WHERE sid = ?", (sid,))

    def jobs(self) -> list:
        return self.db.all("SELECT * FROM job ORDER BY created_utc, rowid")

    def alerts(self, eid: str) -> dict:
        return {r["stage"]: r for r in self.db.all("SELECT * FROM alert WHERE eid = ?", (eid,))}

    def wav_samples(self, clip_row) -> np.ndarray:
        raw = (self.paths.clips / clip_row["path"]).read_bytes()
        return np.frombuffer(raw[44:], dtype="<i2")


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    r = Rig(tmp_path)
    r.calibrate()
    yield r
    r.orch.shutdown()
    r.db.close()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()
