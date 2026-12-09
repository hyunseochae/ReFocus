import { describe, expect, it } from 'vitest';
import type { Segment } from '../shared/contract';
import { buildTranscriptRows, indexSegments, resolveEvidence, seekSeconds, segmentAt } from './evidence';

const seg = (id: string, t0: number, t1: number, flag: Segment['flag'] = 'ok'): Segment => ({ seg_id: id, t0, t1, text: id, flag });
const SEGMENTS = [seg('s1', 4_000, 19_000), seg('s2', 22_000, 41_000), seg('s3', 72_000, 94_000, 'uncertain'), seg('s4', 258_000, 279_000)];

describe('evidence → segment mapping (S12)', () => {
  const index = indexSegments(SEGMENTS);

  it('resolves evidence ids to transcript segments in time order', () => {
    expect(resolveEvidence(['s3', 's1'], index).map((s) => s.seg_id)).toEqual(['s1', 's3']);
  });

  it('drops ids that are not in the transcript instead of inventing a target', () => {
    expect(resolveEvidence(['s2', 'ghost'], index).map((s) => s.seg_id)).toEqual(['s2']);
    expect(resolveEvidence(['ghost'], index)).toEqual([]);
  });

  it('deduplicates repeated ids', () => {
    expect(resolveEvidence(['s2', 's2'], index)).toHaveLength(1);
  });

  it('seeks to the clip-relative start of the segment, in seconds', () => {
    expect(seekSeconds(SEGMENTS[2]!)).toBe(72);
    expect(seekSeconds({ t0: 1_500 })).toBe(1.5);
    expect(seekSeconds({ t0: -20 })).toBe(0);
  });

  it('finds the segment under a playback position (half-open ranges)', () => {
    expect(segmentAt(SEGMENTS, 22_000)?.seg_id).toBe('s2');
    expect(segmentAt(SEGMENTS, 40_999)?.seg_id).toBe('s2');
    expect(segmentAt(SEGMENTS, 41_000)).toBeNull();
    expect(segmentAt(SEGMENTS, 100_000)).toBeNull();
  });
});

describe('transcript rows', () => {
  it('places gaps and the detection marker between segments by clip time', () => {
    const rows = buildTranscriptRows(SEGMENTS, { gaps: [{ at_ms: 251_000, duration_ms: 3_200 }], detected_at_ms: 600_000 });
    expect(rows.map((r) => (r.kind === 'segment' ? r.segment.seg_id : r.kind))).toEqual(['s1', 's2', 's3', 'gap', 's4', 'detection']);
    const gap = rows.find((r) => r.kind === 'gap');
    expect(gap).toMatchObject({ at_ms: 251_000, duration_ms: 3_200 });
  });

  it('keeps a gap as a gap row — no filler segment or text is produced', () => {
    const rows = buildTranscriptRows([], { gaps: [{ at_ms: 10_000, duration_ms: 5_000 }], detected_at_ms: 20_000 });
    expect(rows.filter((r) => r.kind === 'segment')).toHaveLength(0);
    expect(rows.map((r) => r.kind)).toEqual(['gap', 'detection']);
  });

  it('puts markers that share a timestamp before the segment that starts there', () => {
    const rows = buildTranscriptRows([seg('a', 5_000, 9_000)], { gaps: [{ at_ms: 5_000, duration_ms: 1_000 }], detected_at_ms: 5_000 });
    expect(rows.map((r) => r.kind)).toEqual(['gap', 'detection', 'segment']);
  });

  it('sorts unsorted input and works without a clip', () => {
    const rows = buildTranscriptRows([SEGMENTS[3]!, SEGMENTS[0]!], null);
    expect(rows.map((r) => (r.kind === 'segment' ? r.segment.seg_id : r.kind))).toEqual(['s1', 's4']);
  });
});
