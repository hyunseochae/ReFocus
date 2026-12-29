"""Unit — the whole-session recording (DECISION DEC-048): the time <-> position map and the
file it is written to. T-22 (what is kept), T-24 (sealing)."""

from __future__ import annotations

import wave

import numpy as np
import pytest

from refocus.recording import HEADER_BYTES, Gap, SessionRecorder, Timeline, file_sha256, seal_part, wav_header

RATE = 16_000


def pcm(start: int, n: int) -> np.ndarray:
    """PCM whose value encodes the absolute sample index (mod 30000)."""
    return (np.arange(start, start + n, dtype=np.int64) % 30000).astype(np.int16)


def read(path) -> np.ndarray:
    return np.frombuffer(path.read_bytes()[HEADER_BYTES:], dtype="<i2")


# ----------------------------------------------------------------------------- timeline
def test_timeline_without_gaps_is_16_samples_per_millisecond():
    tl = Timeline(1_000, total=10 * RATE)
    assert tl.time_of(0) == 1_000 and tl.time_of(RATE) == 2_000 and tl.end_ms() == 11_000
    assert tl.sample_at(1_000) == 0 and tl.sample_at(1_001) == 16 and tl.sample_at(11_000) == 10 * RATE
    assert tl.sample_at(0) == 0 and tl.sample_at(99_000) == 10 * RATE  # clamped at both ends
    assert tl.audio_ms_at(3_500) == 2_500


def test_a_gap_shifts_everything_after_it_and_a_time_inside_it_maps_to_its_edge():
    tl = Timeline(0, total=10 * RATE, gaps=[Gap(5 * RATE, 60_000)])  # a minute's pause after 5 s
    assert tl.time_of(5 * RATE - 1) == 4_999 and tl.time_of(5 * RATE) == 65_000
    assert tl.end_ms() == 70_000
    assert tl.audio_ms_at(4_000) == 4_000
    for inside in (5_000, 5_001, 30_000, 64_999):
        assert tl.audio_ms_at(inside) == 5_000  # nothing was recorded then: the position does not move
    assert tl.audio_ms_at(65_000) == 5_000 and tl.audio_ms_at(66_500) == 6_500


def test_gaps_at_the_same_place_add_up_and_empty_gaps_are_ignored():
    tl = Timeline(0)
    tl.total = RATE
    tl.add_gap(300)
    tl.add_gap(0)
    tl.add_gap(-5)
    tl.add_gap(200)
    assert tl.gaps == [Gap(RATE, 500)]
    tl.total = 2 * RATE
    tl.add_gap(100)
    assert tl.gaps == [Gap(RATE, 500), Gap(2 * RATE, 100)] and tl.end_ms() == 2_600


# ----------------------------------------------------------------------------- recorder
def test_samples_go_to_a_part_file_as_they_arrive_and_sealing_makes_the_wav(tmp_path):
    final = tmp_path / "rec.wav"
    rec = SessionRecorder(final)
    assert rec.part.name == "rec.wav.part" and rec.part.is_file() and not final.exists()
    assert rec.samples == 0 and rec.start_ms is None
    rec.push(pcm(0, 100))  # before any capture began: ignored
    rec.begin_segment(5_000)
    for i in range(10):
        rec.push(pcm(i * RATE, RATE))
    assert rec.samples == 10 * RATE and rec.start_ms == 5_000 and rec.end_ms() == 15_000
    rec.checkpoint()
    assert rec.part.stat().st_size == HEADER_BYTES + 10 * RATE * 2  # on disk before the session ends
    rec.close()
    sha, size, samples = seal_part(rec.part, final)
    assert samples == 10 * RATE and size == HEADER_BYTES + 10 * RATE * 2
    assert final.is_file() and not rec.part.exists() and sha == file_sha256(final)
    with wave.open(str(final), "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()) == (RATE, 1, 2, 10 * RATE)
    assert np.array_equal(read(final), pcm(0, 10 * RATE))  # sample-exact, in order


def test_a_pause_or_a_lost_microphone_is_a_gap_never_silence(tmp_path):
    rec = SessionRecorder(tmp_path / "rec.wav")
    rec.begin_segment(0)
    rec.push(pcm(0, 5 * RATE))
    rec.end_segment()  # pause
    rec.push(pcm(0, RATE))  # samples that still arrive are not written
    rec.begin_segment(65_000)  # resumed a minute later
    rec.push(pcm(5 * RATE, 3 * RATE))
    rec.mark_gap(250)  # an overrun inside the capture
    rec.push(pcm(8 * RATE, RATE))
    assert rec.samples == 9 * RATE
    assert rec.gaps == [Gap(5 * RATE, 60_000), Gap(8 * RATE, 250)]
    assert rec.end_ms() == 9_000 + 60_000 + 250
    assert rec.timeline.audio_ms_at(66_000) == 6_000
    rec.close()
    _sha, _size, samples = seal_part(rec.part, rec.final)
    assert samples == 9 * RATE and np.array_equal(read(rec.final), pcm(0, 9 * RATE))


def test_a_crashed_recording_seals_from_what_reached_the_disk(tmp_path):
    part = tmp_path / "dead.wav.part"
    body = pcm(0, RATE).astype("<i2").tobytes()
    part.write_bytes(wav_header(0) + body + b"\x7f")  # header never patched, and a torn last sample
    sha, size, samples = seal_part(part, tmp_path / "dead.wav")
    assert samples == RATE and size == HEADER_BYTES + RATE * 2
    with wave.open(str(tmp_path / "dead.wav"), "rb") as w:
        assert w.getnframes() == RATE
    assert np.array_equal(read(tmp_path / "dead.wav"), pcm(0, RATE)) and sha == file_sha256(tmp_path / "dead.wav")


def test_discard_removes_the_file_and_a_closed_recorder_takes_nothing(tmp_path):
    rec = SessionRecorder(tmp_path / "rec.wav")
    rec.begin_segment(0)
    rec.push(pcm(0, RATE))
    rec.discard()
    assert list(tmp_path.iterdir()) == [] and rec.closed
    rec.push(pcm(0, RATE))
    rec.begin_segment(9_000)
    rec.mark_gap(100)
    rec.checkpoint()
    rec.close()
    rec.discard()  # twice is harmless
    assert rec.samples == RATE and list(tmp_path.iterdir()) == []


def test_only_pcm16_is_accepted(tmp_path):
    rec = SessionRecorder(tmp_path / "rec.wav")
    rec.begin_segment(0)
    with pytest.raises(TypeError):
        rec.push(np.zeros(10, dtype=np.float32))
    rec.push(np.zeros(0, dtype=np.int16))
    assert rec.samples == 0
    rec.discard()
