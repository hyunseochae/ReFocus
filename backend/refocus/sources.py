"""Device source interfaces. Real devices live in devices.py, simulated ones in devtools.py.

A source runs its own thread(s) and never touches orchestrator state: it only posts
messages. The orchestrator loop is the single consumer and single state writer, so a
source can always be closed (joined) safely while the orchestrator holds its lock.

Messages (first two fields are always kind and generation):
  ("frame", gen, Frame, preview | None)   ("cam_error", gen, code)
  ("audio_start", gen, first_sample_ms)   ("audio", gen, pcm_int16)
  ("audio_gap", gen, duration_ms)         ("mic_lost", gen)
"""

from __future__ import annotations

from typing import Callable, Protocol

Post = Callable[[tuple], None]


class DeviceError(Exception):
    """code: 'no_device' | 'busy' | 'read_failed' | 'format'"""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class CameraSource(Protocol):
    name: str | None

    def device_key(self, device_id: str | None) -> str: ...

    def open(self, device_id: str | None, post: Post, gen: int) -> None: ...

    def close(self) -> None: ...

    @property
    def is_open(self) -> bool: ...


class MicSource(Protocol):
    name: str | None

    def open(self, device_id: str | None, post: Post, gen: int) -> None: ...

    def close(self) -> None: ...

    @property
    def is_open(self) -> bool: ...


class NullCamera:
    """Placeholder used by tests that feed frames directly."""

    name: str | None = "test-camera"

    def __init__(self) -> None:
        self.preview_image = False  # what the orchestrator asked for; this camera has no pixels
        self._open = False
        self.fail_with: str | None = None
        self.opens = 0

    def device_key(self, device_id: str | None) -> str:
        return device_id or "default"

    def open(self, device_id: str | None, post: Post, gen: int) -> None:
        if self.fail_with:
            raise DeviceError(self.fail_with)
        self._open = True
        self.opens += 1

    def close(self) -> None:
        self._open = False

    @property
    def is_open(self) -> bool:
        return self._open


class NullMic:
    name: str | None = "test-mic"

    def __init__(self) -> None:
        self._open = False
        self.fail_with: str | None = None
        self.opens = 0

    def open(self, device_id: str | None, post: Post, gen: int) -> None:
        if self.fail_with:
            raise DeviceError(self.fail_with)
        self._open = True
        self.opens += 1

    def close(self) -> None:
        self._open = False

    @property
    def is_open(self) -> bool:
        return self._open
