"""RAM audio ring and event clips — pure logic, no devices (FR-22, FR-23, FR-24).

- 16 kHz mono PCM16 in 1-second chunks; only the last 5/10/15 minutes stay in RAM.
- Nothing is written to disk until a drowsiness event is confirmed.
- Clip range = [max(continuous-capture start, confirm - window), awake confirmation)
  measured on the monotonic clock and cut at sample resolution.
- Mic loss / overrun are recorded as real-time gaps. They are never filled with silence.
"""

from __future__ import annotations

import hashlib
import os
import struct
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import config

RATE = config.SAMPLE_RATE
SAMPLES_PER_MS = RATE // 1000  # 16 — exact at 16 kHz
TAIL_TOLERANCE_MS = 250  # same bound as the audio/video sync target (PRD 7)


@dataclass(frozen=True)
class Gap:
    """A hole of `duration_ms` real time located just before sample `at`."""

    at: int
    duration_ms: int


class Timeline:
    """Maps monotonic time <-> sample index for samples separated by gaps."""

    def __init__(self, first_ms: int) -> None:
        self.first_ms = first_ms
        self.total = 0
        self.gaps: list[Gap] = []

    def time_of(self, n: int) -> int:
        gap_ms = sum(g.duration_ms for g in self.gaps if g.at <= n)
        return self.first_ms + n // SAMPLES_PER_MS + gap_ms

    def end_ms(self) -> int:
        return self.time_of(self.total)

    def sample_at(self, t_ms: int) -> int:
        """Largest sample index whose time is <= t_ms (clamped to [0, total])."""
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

    def add_gap(self, duration_ms: int) -> None:
        if duration_ms <= 0:
            return
        if self.gaps and self.gaps[-1].at == self.total:
            last = self.gaps[-1]
            self.gaps[-1] = Gap(last.at, last.duration_ms + duration_ms)
        else:
            self.gaps.append(Gap(self.total, duration_ms))


@dataclass
class SealedAudio:
    parts: list[np.ndarray]
    samples: int
    start_ms: int  # monotonic time of the first sample
    end_ms: int  # requested (half-open) end
    gaps: list[Gap]  # clip-relative

    @property
    def duration_ms(self) -> int:
        return self.samples // SAMPLES_PER_MS


class ClipRecorder:
    """Audio of one event: frozen pre-roll + everything until the awake confirmation."""

    def __init__(self, eid: str, first_ms: int, detected_ms: int) -> None:
        self.eid = eid
        self.detected_ms = detected_ms
        self.timeline = Timeline(first_ms)
        self._parts: list[np.ndarray] = []
        self.end_request_ms: int | None = None
        self.closed = False

    # -- fed by the ring ---------------------------------------------------------------
    def append(self, pcm: np.ndarray) -> None:
        if self.closed or pcm.size == 0:
            return
        self._parts.append(pcm)
        self.timeline.total += int(pcm.size)

    def add_gap(self, duration_ms: int) -> None:
        if not self.closed:
            self.timeline.add_gap(duration_ms)

    def begin_segment(self, first_ms: int) -> None:
        """A new continuous capture started (mic restored)."""
        if self.closed:
            return
        if self.timeline.total == 0:
            self.timeline.first_ms = first_ms
            self.timeline.gaps.clear()
        else:
            self.timeline.add_gap(first_ms - self.timeline.end_ms())

    # -- driven by the orchestrator ----------------------------------------------------
    def request_end(self, end_ms: int) -> None:
        self.end_request_ms = end_ms

    def has_audio_until(self, t_ms: int) -> bool:
        return self.timeline.end_ms() >= t_ms

    def cut(self, end_ms: int) -> SealedAudio:
        """Cut at the half-open end. Later samples are dropped; a missing tail becomes a gap."""
        tl = self.timeline
        n_end = tl.sample_at(end_ms)
        parts: list[np.ndarray] = []
        remaining = n_end
        for p in self._parts:
            if remaining <= 0:
                break
            if p.size <= remaining:
                parts.append(p)
                remaining -= int(p.size)
            else:
                parts.append(p[:remaining])
                remaining = 0
        gaps = [g for g in tl.gaps if g.at < n_end]
        covered_until = tl.first_ms + n_end // SAMPLES_PER_MS + sum(g.duration_ms for g in gaps)
        tail = end_ms - covered_until
        if tail > TAIL_TOLERANCE_MS:
            gaps.append(Gap(n_end, tail))
        self.closed = True
        self._parts = []
        return SealedAudio(parts=parts, samples=n_end, start_ms=tl.first_ms, end_ms=end_ms, gaps=gaps)

    def discard(self) -> None:
        self.closed = True
        self._parts = []


class AudioRing:
    """Holds the current continuous capture only. Not thread-safe: guard with the owner's lock."""

    def __init__(self, window_min: int = config.DEFAULT_BUFFER_MIN) -> None:
        if window_min not in config.BUFFER_CHOICES_MIN:
            raise ValueError(f"buffer must be one of {config.BUFFER_CHOICES_MIN} minutes")
        self.window_min = window_min
        self._pending_window_min = window_min
        self._chunks: deque[np.ndarray] = deque()
        self._base = 0  # segment sample index of the first retained sample
        self._cur = np.empty(config.CHUNK_SAMPLES, dtype=np.int16)
        self._cur_fill = 0
        self._timeline: Timeline | None = None
        self.live = False
        self._recorders: list[ClipRecorder] = []

    # -- configuration -----------------------------------------------------------------
    def set_window(self, window_min: int) -> None:
        """Takes effect at the next continuous-capture start (FR-22)."""
        if window_min not in config.BUFFER_CHOICES_MIN:
            raise ValueError(f"buffer must be one of {config.BUFFER_CHOICES_MIN} minutes")
        self._pending_window_min = window_min

    @property
    def window_samples(self) -> int:
        return self.window_min * 60 * RATE

    @property
    def window_ms(self) -> int:
        return self.window_min * 60_000

    # -- capture -----------------------------------------------------------------------
    def begin_segment(self, first_ms: int) -> None:
        self._drop_samples()
        self.window_min = self._pending_window_min
        self._timeline = Timeline(first_ms)
        self.live = True
        for rec in self._recorders:
            rec.begin_segment(first_ms)

    def end_segment(self) -> None:
        """Mic lost. Retained audio stays usable until the next segment begins."""
        self.live = False

    def push(self, pcm: np.ndarray) -> None:
        if not self.live or self._timeline is None or pcm.size == 0:
            return
        if pcm.dtype != np.int16:
            raise TypeError("PCM16 expected")
        for rec in self._recorders:
            rec.append(pcm)
        self._timeline.total += int(pcm.size)
        offset = 0
        n = int(pcm.size)
        while offset < n:
            take = min(config.CHUNK_SAMPLES - self._cur_fill, n - offset)
            self._cur[self._cur_fill : self._cur_fill + take] = pcm[offset : offset + take]
            self._cur_fill += take
            offset += take
            if self._cur_fill == config.CHUNK_SAMPLES:
                self._chunks.append(self._cur)
                self._cur = np.empty(config.CHUNK_SAMPLES, dtype=np.int16)
                self._cur_fill = 0
        self._evict()

    def mark_gap(self, duration_ms: int) -> None:
        if self._timeline is None or duration_ms <= 0:
            return
        self._timeline.add_gap(duration_ms)
        for rec in self._recorders:
            rec.add_gap(duration_ms)

    def clear(self) -> None:
        """Pause / stop / consent revoked: RAM is emptied (FR-02)."""
        self._drop_samples()
        self._timeline = None
        self.live = False

    def _drop_samples(self) -> None:
        self._chunks.clear()
        self._base = 0
        self._cur = np.empty(config.CHUNK_SAMPLES, dtype=np.int16)
        self._cur_fill = 0

    def _evict(self) -> None:
        assert self._timeline is not None
        keep_from = self._timeline.total - self.window_samples
        while self._chunks and (self._base + config.CHUNK_SAMPLES) <= keep_from:
            self._chunks.popleft()
            self._base += config.CHUNK_SAMPLES

    # -- inspection --------------------------------------------------------------------
    @property
    def has_segment(self) -> bool:
        return self._timeline is not None

    @property
    def total_samples(self) -> int:
        return self._timeline.total if self._timeline else 0

    @property
    def retained_samples(self) -> int:
        return len(self._chunks) * config.CHUNK_SAMPLES + self._cur_fill

    @property
    def segment_first_ms(self) -> int | None:
        return self._timeline.first_ms if self._timeline else None

    def end_ms(self) -> int | None:
        return self._timeline.end_ms() if self._timeline else None

    # -- events ------------------------------------------------------------------------
    def freeze(self, eid: str, confirm_ms: int) -> ClipRecorder | None:
        """Pin the pre-event audio before the ring rotates past it (FR-23).

        start = max(continuous-capture start, confirm - window). The ring keeps rotating;
        overlapping events each get their own copy so they can be deleted independently.
        """
        tl = self._timeline
        if tl is None:
            return None
        start_time = max(tl.first_ms, confirm_ms - self.window_ms)
        start_n = max(tl.sample_at(start_time), self._base)
        rec = ClipRecorder(eid, tl.time_of(start_n), confirm_ms)
        pos = self._base
        for chunk in self._chunks:
            end = pos + config.CHUNK_SAMPLES
            if end > start_n:
                rec.append(chunk if pos >= start_n else chunk[start_n - pos :])
            pos = end
        if self._cur_fill and (pos + self._cur_fill) > start_n:
            lo = max(0, start_n - pos)
            rec.append(self._cur[lo : self._cur_fill].copy())
        for g in tl.gaps:
            if g.at > start_n:
                rec.timeline.gaps.append(Gap(g.at - start_n, g.duration_ms))
        self._recorders.append(rec)
        return rec

    def release(self, rec: ClipRecorder) -> None:
        if rec in self._recorders:
            self._recorders.remove(rec)

    @property
    def open_recorders(self) -> int:
        return len(self._recorders)


def write_wav_atomic(path: Path, audio: SealedAudio) -> tuple[str, int]:
    """Write PCM16 mono WAV to a temp file, fsync, then rename. Returns (sha256, bytes)."""
    data_bytes = audio.samples * 2
    header = b"RIFF" + struct.pack("<I", 36 + data_bytes) + b"WAVE"
    header += b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, RATE, RATE * 2, 2, 16)
    header += b"data" + struct.pack("<I", data_bytes)
    tmp = path.with_name(path.name + ".tmp")
    digest = hashlib.sha256()
    try:
        with open(tmp, "wb") as f:
            f.write(header)
            digest.update(header)
            for part in audio.parts:
                raw = np.ascontiguousarray(part, dtype="<i2").tobytes()
                f.write(raw)
                digest.update(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        finally:
            raise
    return digest.hexdigest(), 44 + data_bytes


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()
