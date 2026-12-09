"""Unit — RAM ring, clip ranges, gaps, WAV sealing. T-22 and the range rules of T-23/T-24."""

from __future__ import annotations

import wave

import numpy as np
import pytest

from refocus.audio_ring import AudioRing, Gap, Timeline, file_sha256, write_wav_atomic

RATE = 16_000


def counter(start: int, n: int) -> np.ndarray:
    return (np.arange(start, start + n, dtype=np.int64) % 30000).astype(np.int16)


def fill(ring: AudioRing, seconds: int, start: int = 0, block: int = 1600) -> int:
    pos = start
    end = start + seconds * RATE
    while pos < end:
        n = min(block, end - pos)
        ring.push(counter(pos, n))
        pos += n
    return pos


def concat(parts) -> np.ndarray:
    return np.concatenate(parts) if parts else np.empty(0, dtype=np.int16)


@pytest.mark.parametrize("minutes", [5, 10, 15])
def test_t22_sixteen_minute_fixture_keeps_exactly_the_selected_window(minutes):
    ring = AudioRing(minutes)
    ring.begin_segment(0)
    total = fill(ring, 16 * 60)
    confirm_ms = 16 * 60_000
    rec = ring.freeze("e", confirm_ms)
    audio = rec.cut(confirm_ms)
    data = concat(audio.parts)
    expected_start = total - minutes * 60 * RATE
    assert audio.samples == minutes * 60 * RATE
    assert audio.start_ms == confirm_ms - minutes * 60_000
    assert int(data[0]) == expected_start % 30000  # first sample index
    assert int(data[-1]) == (total - 1) % 30000  # last sample index
    assert np.array_equal(data, counter(expected_start, audio.samples))
    # Only the window stays in RAM (one-second chunk granularity).
    assert ring.retained_samples <= (minutes * 60 + 1) * RATE


def test_t22_three_minutes_into_the_session_recovers_three_minutes():
    ring = AudioRing(10)
    ring.begin_segment(50_000)
    fill(ring, 180)
    audio = ring.freeze("e", 50_000 + 180_000).cut(50_000 + 180_000)
    assert audio.samples == 180 * RATE and audio.start_ms == 50_000


def test_t22_window_change_applies_from_the_next_continuous_capture():
    ring = AudioRing(10)
    ring.begin_segment(0)
    ring.set_window(5)
    assert ring.window_min == 10
    ring.begin_segment(1_000_000)
    assert ring.window_min == 5
    with pytest.raises(ValueError):
        ring.set_window(7)


def test_t23_freeze_pins_pre_roll_while_the_ring_keeps_rotating():
    ring = AudioRing(5)
    ring.begin_segment(0)
    pos = fill(ring, 400)
    rec = ring.freeze("e1", 400_000)
    pos = fill(ring, 600, start=pos)  # the ring rotates far past the frozen range
    audio = rec.cut(400_000 + 30_000)
    data = concat(audio.parts)
    assert audio.samples == (300 + 30) * RATE
    assert np.array_equal(data, counter(100 * RATE, audio.samples))


def test_t23_overlapping_events_get_independent_copies():
    ring = AudioRing(5)
    ring.begin_segment(0)
    pos = fill(ring, 120)
    a = ring.freeze("a", 120_000)
    pos = fill(ring, 20, start=pos)
    first = a.cut(140_000)
    ring.release(a)
    pos = fill(ring, 70, start=pos)
    b = ring.freeze("b", 210_000)
    fill(ring, 10, start=pos)
    second = b.cut(220_000)
    d1, d2 = concat(first.parts), concat(second.parts)
    assert np.array_equal(d1, counter(0, 140 * RATE))
    assert np.array_equal(d2, counter(0, 220 * RATE))  # shares samples with the first clip


def test_t24_half_open_end_cut_at_sample_resolution():
    ring = AudioRing(10)
    ring.begin_segment(0)
    pos = fill(ring, 20 * 60)  # confirmation at 20:00
    rec = ring.freeze("e", 1_200_000)
    fill(ring, 40, start=pos)
    audio = rec.cut(1_200_000 + 35_000)  # awake at 20:35 -> 635 s from 10:00
    assert audio.samples == 635 * RATE
    assert audio.start_ms == 600_000 and audio.end_ms == 1_235_000
    assert audio.duration_ms == 635_000
    assert int(concat(audio.parts)[-1]) == (1_235 * RATE - 1) % 30000  # the sample at the end time is excluded


def test_cut_inside_a_block_uses_millisecond_position():
    ring = AudioRing(5)
    ring.begin_segment(1000)
    fill(ring, 10)
    rec = ring.freeze("e", 9_000)
    audio = rec.cut(9_437)
    assert audio.samples == (9_437 - 1000) * 16


def test_overrun_gap_is_kept_as_real_time_not_silence():
    ring = AudioRing(5)
    ring.begin_segment(0)
    pos = fill(ring, 10)
    ring.mark_gap(2_000)  # 2 s lost between 10 s and 12 s
    pos = fill(ring, 8, start=pos)  # samples for 12 s..20 s
    rec = ring.freeze("e", 20_000)
    audio = rec.cut(20_000)
    assert audio.samples == 18 * RATE  # nothing invented for the hole
    assert audio.gaps == [Gap(10 * RATE, 2_000)]
    assert ring.end_ms() == 20_000


def test_mic_loss_then_restore_starts_a_new_continuous_segment():
    ring = AudioRing(5)
    ring.begin_segment(0)
    pos = fill(ring, 60)
    rec = ring.freeze("e", 60_000)  # event open when the mic drops
    pos = fill(ring, 5, start=pos)
    ring.end_segment()
    ring.push(counter(0, 1600))  # ignored while not live
    ring.begin_segment(75_000)  # restored 10 s later
    fill(ring, 5, start=pos)
    audio = rec.cut(80_000)
    assert audio.samples == 70 * RATE
    assert audio.gaps == [Gap(65 * RATE, 10_000)]
    # A later event cannot reach back across the disconnect.
    later = ring.freeze("e2", 80_000).cut(80_000)
    assert later.start_ms == 75_000 and later.samples == 5 * RATE


def test_missing_tail_is_reported_as_a_gap():
    ring = AudioRing(5)
    ring.begin_segment(0)
    fill(ring, 30)
    rec = ring.freeze("e", 30_000)
    ring.end_segment()
    audio = rec.cut(50_000)  # 20 s without a microphone before the confirmation
    assert audio.samples == 30 * RATE
    assert audio.gaps == [Gap(30 * RATE, 20_000)]


def test_clear_empties_ram_and_no_segment_means_no_clip():
    ring = AudioRing(5)
    ring.begin_segment(0)
    fill(ring, 30)
    ring.clear()
    assert ring.retained_samples == 0 and not ring.has_segment
    assert ring.freeze("e", 30_000) is None


def test_timeline_roundtrip_with_gaps():
    tl = Timeline(1000)
    tl.total = 10 * RATE
    tl.gaps = [Gap(2 * RATE, 500), Gap(5 * RATE, 1500)]
    assert tl.time_of(0) == 1000
    assert tl.time_of(2 * RATE) == 1000 + 2000 + 500
    assert tl.sample_at(1000 + 2000 + 250) == 2 * RATE  # inside the first hole
    assert tl.sample_at(tl.time_of(7 * RATE)) == 7 * RATE
    assert tl.end_ms() == 1000 + 10_000 + 2000


def test_wav_is_written_atomically_with_a_matching_hash(tmp_path):
    ring = AudioRing(5)
    ring.begin_segment(0)
    fill(ring, 3)
    audio = ring.freeze("e", 3_000).cut(3_000)
    target = tmp_path / "clip.wav"
    sha, size = write_wav_atomic(target, audio)
    assert not (tmp_path / "clip.wav.tmp").exists()
    assert size == 44 + 3 * RATE * 2 == target.stat().st_size
    assert sha == file_sha256(target)
    with wave.open(str(target), "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()) == (RATE, 1, 2, 3 * RATE)
        assert np.array_equal(np.frombuffer(w.readframes(w.getnframes()), dtype="<i2"), counter(0, 3 * RATE))


def test_failed_write_leaves_no_file(tmp_path):
    ring = AudioRing(5)
    ring.begin_segment(0)
    fill(ring, 1)
    audio = ring.freeze("e", 1_000).cut(1_000)
    with pytest.raises(OSError):
        write_wav_atomic(tmp_path / "missing-dir" / "clip.wav", audio)
    assert list(tmp_path.iterdir()) == []
