import { describe, expect, it } from 'vitest';
import { formatAwake, formatClock, formatDuration, formatPercent, formatTimecode, interpolateActiveMs, interpolateElapsedMs } from './time';

describe('active-time interpolation (S05)', () => {
  it('adds the local time since the snapshot while an interval is open', () => {
    expect(interpolateActiveMs({ active_ms: 60_000, ticking: true }, 1_000, 3_500)).toBe(62_500);
  });

  it('does not advance while paused (pauses are excluded from active time)', () => {
    expect(interpolateActiveMs({ active_ms: 60_000, ticking: false }, 1_000, 90_000)).toBe(60_000);
  });

  it('freezes when the backend is not alive — the UI must not pretend to be collecting', () => {
    expect(interpolateActiveMs({ active_ms: 60_000, ticking: true }, 1_000, 9_000, false)).toBe(60_000);
  });

  it('never goes below the reported value if the local clock reading is older than the snapshot', () => {
    expect(interpolateActiveMs({ active_ms: 60_000, ticking: true }, 5_000, 4_000)).toBe(60_000);
  });

  it('caps monotonic counters (20 s calibration, 60 s alert limit)', () => {
    expect(interpolateElapsedMs(19_000, 0, 5_000, true, 20_000)).toBe(20_000);
    expect(interpolateElapsedMs(19_000, 0, 5_000, false, 20_000)).toBe(19_000);
    expect(interpolateElapsedMs(1_000, 100, 600, true)).toBe(1_500);
  });
});

describe('formatting', () => {
  it('formats the session clock as H:MM:SS', () => {
    expect(formatClock(0)).toBe('0:00:00');
    expect(formatClock(47 * 60_000 + 12_000)).toBe('0:47:12');
    expect(formatClock(3_723_000)).toBe('1:02:03');
  });

  it('formats clip positions as MM:SS', () => {
    expect(formatTimecode(72_000)).toBe('01:12');
    expect(formatTimecode(635_000)).toBe('10:35');
    expect(formatTimecode(3_723_000)).toBe('1:02:03');
  });

  it('formats durations in Korean units', () => {
    expect(formatDuration(35_000)).toBe('35초');
    expect(formatDuration(635_000)).toBe('10분 35초');
    expect(formatDuration(600_000)).toBe('10분');
    expect(formatDuration(3_720_000)).toBe('1시간 2분');
  });

  it('floors the valid-frame ratio so a rejected 79.x % is never shown as 80 %', () => {
    expect(formatPercent(0.796)).toBe('79%');
    expect(formatPercent(0.8)).toBe('80%');
    expect(formatPercent(null)).toBe('—');
  });
});

describe('awake time (S13): NULL stays empty', () => {
  it('renders an unconfirmed reaction as an empty value with a qualifier, never as 0', () => {
    const view = formatAwake(null);
    expect(view.confirmed).toBe(false);
    expect(view.text).toBe('—');
    expect(view.note).toBe('확인되지 않음');
    expect(view.text).not.toMatch(/0/);
  });

  it('treats undefined and NaN like NULL', () => {
    expect(formatAwake(undefined).confirmed).toBe(false);
    expect(formatAwake(Number.NaN).text).toBe('—');
  });

  it('renders a confirmed time, including a genuine 0 ms, as a value', () => {
    expect(formatAwake(35_000)).toEqual({ text: '35초', note: null, confirmed: true });
    expect(formatAwake(0).confirmed).toBe(true);
  });
});
