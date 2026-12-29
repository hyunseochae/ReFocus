"""The recording of one whole session (DECISION DEC-048) — pure logic plus one file.

- 16 kHz mono PCM16, appended to `<name>.part` as it arrives: a lecture is too long to keep
  in RAM, and a crash must not lose all of it.
- Nothing is recorded without the microphone, and the microphone is opened only with
  recording permission — that gate is the orchestrator's.
- Time without samples (pause, microphone lost, overrun) is a gap on the timeline. It is
  never filled with silence, so a position in the file maps back to the real time it was
  spoken at.
- Sealing = patch the WAV header, flush to disk, rename to the final name, hash.
"""

from __future__ import annotations

import hashlib
import os
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import config

RATE = config.SAMPLE_RATE
SAMPLES_PER_MS = RATE // 1000  # 16 — exact at 16 kHz
HEADER_BYTES = 44
PART_SUFFIX = ".part"


@dataclass(frozen=True)
class Gap:
    """A hole of `duration_ms` real time located just before sample `at`."""

    at: int
    duration_ms: int


class Timeline:
    """Maps monotonic time <-> sample index for samples separated by gaps."""

    def __init__(self, first_ms: int, total: int = 0, gaps: list[Gap] | None = None) -> None:
        self.first_ms = first_ms
        self.total = total
        self.gaps: list[Gap] = list(gaps or [])

    def time_of(self, n: int) -> int:
        gap_ms = sum(g.duration_ms for g in self.gaps if g.at <= n)
        return self.first_ms + n // SAMPLES_PER_MS + gap_ms

    def end_ms(self) -> int:
        return self.time_of(self.total)

    def sample_at(self, t_ms: int) -> int:
        """Largest sample index whose time is <= t_ms (clamped to [0, total]). A time that
        falls inside a gap maps to the sample the gap sits in front of."""
        rel = t_ms - self.first_ms
        if rel <= 0:
            return 0
        gap_acc = 0
        for g in self.gaps:  # gaps are appended in increasing `at`
            gap_start = g.at // SAMPLES_PER_MS + gap_acc
            if rel <= gap_start:
                break
            if rel < gap_start + g.duration_ms:
                return min(g.at, self.total)
            gap_acc += g.duration_ms
        return max(0, min((rel - gap_acc) * SAMPLES_PER_MS, self.total))

    def audio_ms_at(self, t_ms: int) -> int:
        """Position in the recording, in ms from its first sample, of monotonic time t_ms."""
        return self.sample_at(t_ms) // SAMPLES_PER_MS

    def add_gap(self, duration_ms: int) -> None:
        if duration_ms <= 0:
            return
        if self.gaps and self.gaps[-1].at == self.total:
            last = self.gaps[-1]
            self.gaps[-1] = Gap(last.at, last.duration_ms + duration_ms)
        else:
            self.gaps.append(Gap(self.total, duration_ms))


def wav_header(data_bytes: int) -> bytes:
    header = b"RIFF" + struct.pack("<I", 36 + data_bytes) + b"WAVE"
    header += b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, RATE, RATE * 2, 2, 16)
    header += b"data" + struct.pack("<I", data_bytes)
    return header


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def seal_part(part: Path, final: Path) -> tuple[str, int, int]:
    """Turn a `.part` file into the finished WAV. Returns (sha256, bytes, samples).

    The sample count comes from the file itself, so the same call seals a recording after
    a normal stop and one left behind by a crash. A trailing odd byte is dropped."""
    size = os.path.getsize(part)
    samples = max(0, size - HEADER_BYTES) // 2
    data_bytes = samples * 2
    with open(part, "r+b") as f:
        f.seek(0)
        f.write(wav_header(data_bytes))
        f.truncate(HEADER_BYTES + data_bytes)
        f.flush()
        os.fsync(f.fileno())
    os.replace(part, final)
    return file_sha256(final), HEADER_BYTES + data_bytes, samples


class SessionRecorder:
    """Appends the session's audio to one file. Not thread-safe: guard with the owner's lock."""

    def __init__(self, final: Path) -> None:
        self.final = final
        self.part = final.with_name(final.name + PART_SUFFIX)
        self.timeline: Timeline | None = None
        self.live = False  # a continuous capture is feeding it right now
        self.closed = False
        # A large buffer: a write is a memory copy; the disk is touched about twice a minute
        # and at every checkpoint.
        self._f = open(self.part, "wb", buffering=1 << 20)
        self._f.write(wav_header(0))

    # -- capture -----------------------------------------------------------------------
    def begin_segment(self, first_ms: int) -> None:
        """A continuous capture starts: the first one, or after a pause / a lost microphone."""
        if self.closed:
            return
        if self.timeline is None:
            self.timeline = Timeline(first_ms)
        else:
            self.timeline.add_gap(first_ms - self.timeline.end_ms())
        self.live = True

    def end_segment(self) -> None:
        self.live = False

    def push(self, pcm: np.ndarray) -> None:
        if self.closed or not self.live or self.timeline is None or pcm.size == 0:
            return
        if pcm.dtype != np.int16:
            raise TypeError("PCM16 expected")
        self._f.write(np.ascontiguousarray(pcm, dtype="<i2").tobytes())
        self.timeline.total += int(pcm.size)

    def mark_gap(self, duration_ms: int) -> None:
        if self.closed or self.timeline is None:
            return
        self.timeline.add_gap(int(duration_ms))

    # -- inspection --------------------------------------------------------------------
    @property
    def samples(self) -> int:
        return self.timeline.total if self.timeline else 0

    @property
    def start_ms(self) -> int | None:
        return self.timeline.first_ms if self.timeline else None

    @property
    def gaps(self) -> list[Gap]:
        return list(self.timeline.gaps) if self.timeline else []

    def end_ms(self) -> int | None:
        return self.timeline.end_ms() if self.timeline else None

    # -- lifecycle ---------------------------------------------------------------------
    def checkpoint(self) -> None:
        """Hand what is buffered to the OS, so a crash loses seconds, not minutes."""
        if not self.closed:
            self._f.flush()

    def close(self) -> None:
        """Stop writing. The `.part` file stays, ready for seal_part()."""
        if self.closed:
            return
        self.closed = True
        self.live = False
        self._f.close()

    def discard(self) -> None:
        """Permission withdrawn: the file goes, now."""
        if not self.closed:
            self.closed = True
            self.live = False
            try:
                self._f.close()
            except OSError:
                pass
        try:
            self.part.unlink(missing_ok=True)
        except OSError:
            pass
