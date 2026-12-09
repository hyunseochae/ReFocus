"""Clocks.

Range math uses the monotonic clock only (SPEC 9.1 동기화). The system clock is for display:
a wall-clock adjustment must never move an audio range or an alert stage.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Protocol


class Clock(Protocol):
    def now_ms(self) -> int: ...

    def utc_now(self) -> datetime: ...


class RealClock:
    def now_ms(self) -> int:
        return time.monotonic_ns() // 1_000_000

    def utc_now(self) -> datetime:
        return datetime.now(timezone.utc)


class FakeClock:
    """Deterministic clock for tests and the dev build (FR-36)."""

    def __init__(self, start_ms: int = 1_000_000, start_utc: datetime | None = None) -> None:
        self._ms = start_ms
        self._origin_ms = start_ms
        self._origin_utc = start_utc or datetime(2026, 12, 9, 1, 0, 0, tzinfo=timezone.utc)

    def now_ms(self) -> int:
        return self._ms

    def utc_now(self) -> datetime:
        return self._origin_utc + timedelta(milliseconds=self._ms - self._origin_ms)

    def advance(self, ms: int) -> int:
        if ms < 0:
            raise ValueError("a monotonic clock cannot go back")
        self._ms += ms
        return self._ms

    def set(self, ms: int) -> None:
        if ms < self._ms:
            raise ValueError("a monotonic clock cannot go back")
        self._ms = ms


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_iso(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))
