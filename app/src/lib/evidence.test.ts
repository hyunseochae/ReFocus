import { describe, expect, it } from 'vitest';
import type { DozedRange, Segment } from '../shared/contract';
import { buildTranscriptRows, citesDozed, firstSegmentOf, indexSegments, resolveEvidence, seekSeconds, segmentAt } from './evidence';

const seg = (id: string, t0: number, t1: number, flag: Segment['flag'] = 'ok', dozed = false): Segment => ({ seg_id: id, t0, t1, text: id, flag, dozed });
const range = (eid: string, t0: number, t1: number): DozedRange => ({
  eid,
  t0,
  t1,
  detected_utc: '2026-12-09T05:00:00.000Z',
  closed_utc: '2026-12-09T05:00:30.000Z',
  reason: 'eye_closure',
  reaction: 'direct',
});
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

  it('seeks to the start of the segment in the recording, in seconds', () => {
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
  const kinds = (rows: ReturnType<typeof buildTranscriptRows>) => rows.map((r) => (r.kind === 'segment' ? r.segment.seg_id : r.kind));

  it('places gaps and the start and end of a dozed range between segments by recording time', () => {
    const rows = buildTranscriptRows(SEGMENTS, { gaps: [{ at_ms: 251_000, duration_ms: 3_200 }] }, [range('e1', 60_000, 100_000)]);
    expect(kinds(rows)).toEqual(['s1', 's2', 'dozed_start', 's3', 'dozed_end', 'gap', 's4']);
    const gap = rows.find((r) => r.kind === 'gap');
    expect(gap).toMatchObject({ at_ms: 251_000, duration_ms: 3_200 });
  });

  it('puts the start mark in front of a segment that was already being spoken when the range began', () => {
    // s2 runs 22 s ~ 41 s; the user dozed from 30 s: the whole segment is inside the marks.
    const rows = buildTranscriptRows(SEGMENTS, null, [range('e1', 30_000, 80_000)]);
    expect(kinds(rows)).toEqual(['s1', 'dozed_start', 's2', 's3', 'dozed_end', 's4']);
  });

  it('marks every range, in order, when the user dozed more than once', () => {
    const rows = buildTranscriptRows(SEGMENTS, null, [range('e1', 4_000, 19_000), range('e2', 258_000, 279_000)]);
    expect(kinds(rows)).toEqual(['dozed_start', 's1', 'dozed_end', 's2', 's3', 'dozed_start', 's4', 'dozed_end']);
  });

  it('keeps a gap as a gap row — no filler segment or text is produced', () => {
    const rows = buildTranscriptRows([], { gaps: [{ at_ms: 10_000, duration_ms: 5_000 }] }, [range('e1', 20_000, 25_000)]);
    expect(rows.filter((r) => r.kind === 'segment')).toHaveLength(0);
    expect(rows.map((r) => r.kind)).toEqual(['gap', 'dozed_start', 'dozed_end']);
  });

  it('puts markers that share a timestamp before the segment that starts there', () => {
    const rows = buildTranscriptRows([seg('a', 5_000, 9_000)], { gaps: [{ at_ms: 5_000, duration_ms: 1_000 }] }, [range('e1', 5_000, 9_000)]);
    expect(rows.map((r) => r.kind)).toEqual(['gap', 'dozed_start', 'segment', 'dozed_end']);
  });

  it('sorts unsorted input and works without a clip or any dozed range', () => {
    const rows = buildTranscriptRows([SEGMENTS[3]!, SEGMENTS[0]!], null);
    expect(kinds(rows)).toEqual(['s1', 's4']);
  });
});

describe('dozed ranges (DEC-048)', () => {
  const marked = [seg('a', 0, 5_000), seg('b', 5_000, 9_000, 'ok', true), seg('c', 9_000, 12_000, 'ok', true), seg('d', 12_000, 20_000)];
  const index = indexSegments(marked);

  it('tells whether a summary sentence rests on something said while the user dozed', () => {
    expect(citesDozed({ evidence: ['a', 'd'] }, index)).toBe(false);
    expect(citesDozed({ evidence: ['a', 'c'] }, index)).toBe(true);
    expect(citesDozed({ evidence: ['ghost'] }, index)).toBe(false);
    expect(citesDozed({ evidence: [] }, index)).toBe(false);
  });

  it('finds the first words of a range, or nothing when nothing was said in it', () => {
    expect(firstSegmentOf({ t0: 6_000, t1: 11_000 }, marked)?.seg_id).toBe('b');
    expect(firstSegmentOf({ t0: 9_000, t1: 9_500 }, marked)?.seg_id).toBe('c');
    expect(firstSegmentOf({ t0: 30_000, t1: 40_000 }, marked)).toBeNull();
  });
});
