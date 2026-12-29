import type { Cited, ClipView, DozedRange, Segment } from '../shared/contract';

export type SegmentIndex = ReadonlyMap<string, Segment>;

export function indexSegments(segments: readonly Segment[]): SegmentIndex {
  const map = new Map<string, Segment>();
  for (const s of segments) map.set(s.seg_id, s);
  return map;
}

/**
 * Evidence chips of one summary sentence → the transcript segments that exist, in time order.
 * IDs that are not in the transcript are dropped: the UI never links to (or invents) a segment
 * it cannot show.
 */
export function resolveEvidence(evidence: readonly string[], index: SegmentIndex): Segment[] {
  const seen = new Set<string>();
  const out: Segment[] = [];
  for (const id of evidence) {
    if (seen.has(id)) continue;
    seen.add(id);
    const seg = index.get(id);
    if (seg) out.push(seg);
  }
  return out.sort((a, b) => a.t0 - b.t0);
}

/** True when a summary sentence rests on something said while the user dozed (DEC-048). */
export function citesDozed(item: Pick<Cited, 'evidence'>, index: SegmentIndex): boolean {
  return item.evidence.some((id) => index.get(id)?.dozed === true);
}

/** Audio position (seconds) to seek to when a segment is chosen: its start in the recording. */
export function seekSeconds(segment: Pick<Segment, 't0'>): number {
  return Math.max(0, segment.t0) / 1000;
}

/** The segment being spoken at a clip position, for the "now playing" highlight. */
export function segmentAt(segments: readonly Segment[], positionMs: number): Segment | null {
  for (const s of segments) {
    if (positionMs >= s.t0 && positionMs < s.t1) return s;
  }
  return null;
}

export type TranscriptRow =
  | { kind: 'segment'; key: string; segment: Segment }
  | { kind: 'gap'; key: string; at_ms: number; duration_ms: number }
  | { kind: 'dozed_start'; key: string; range: DozedRange }
  | { kind: 'dozed_end'; key: string; range: DozedRange };

/**
 * Transcript in time order with the real-time holes (a pause, mic loss, overrun) and the
 * beginning and end of every dozed range placed where they belong. Gaps are shown as gaps —
 * no filler text. A segment that straddles a mark stays whole; its own `dozed` flag says
 * whether it is highlighted.
 */
export function buildTranscriptRows(
  segments: readonly Segment[],
  clip: Pick<ClipView, 'gaps'> | null,
  dozed: readonly DozedRange[] = [],
): TranscriptRow[] {
  type Marker = { at: number; order: number; row: TranscriptRow };
  const items: Marker[] = [];
  [...segments]
    .sort((a, b) => a.t0 - b.t0)
    .forEach((segment) => items.push({ at: segment.t0, order: 3, row: { kind: 'segment', key: segment.seg_id, segment } }));
  if (clip) {
    clip.gaps.forEach((g, i) =>
      items.push({ at: g.at_ms, order: 1, row: { kind: 'gap', key: `gap-${i}-${g.at_ms}`, at_ms: g.at_ms, duration_ms: g.duration_ms } }),
    );
  }
  dozed.forEach((range) => {
    // The start goes in front of the first segment that is at least partly inside the range.
    const first = segments.filter((s) => s.t1 > range.t0 && s.t0 < range.t1).sort((a, b) => a.t0 - b.t0)[0];
    items.push({ at: first ? Math.min(first.t0, range.t0) : range.t0, order: 2, row: { kind: 'dozed_start', key: `dozed-${range.eid}`, range } });
    items.push({ at: range.t1, order: 0, row: { kind: 'dozed_end', key: `awake-${range.eid}`, range } });
  });
  return items.sort((a, b) => a.at - b.at || a.order - b.order).map((m) => m.row);
}

/** The first transcript segment of a dozed range, to scroll to when the range is chosen. */
export function firstSegmentOf(range: Pick<DozedRange, 't0' | 't1'>, segments: readonly Segment[]): Segment | null {
  return [...segments].sort((a, b) => a.t0 - b.t0).find((s) => s.t1 > range.t0 && s.t0 < range.t1) ?? null;
}
