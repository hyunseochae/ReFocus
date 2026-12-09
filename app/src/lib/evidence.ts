import type { ClipView, Segment } from '../shared/contract';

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

/** Audio position (seconds) to seek to when a segment is chosen: its clip-relative start. */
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
  | { kind: 'detection'; key: string; at_ms: number };

/**
 * Transcript in time order with the real-time holes (mic loss / overrun) and the drowsiness
 * confirmation marker placed where they belong. Gaps are shown as gaps — no filler text.
 */
export function buildTranscriptRows(
  segments: readonly Segment[],
  clip: Pick<ClipView, 'gaps' | 'detected_at_ms'> | null,
): TranscriptRow[] {
  type Marker = { at: number; order: number; row: TranscriptRow };
  const items: Marker[] = [];
  [...segments]
    .sort((a, b) => a.t0 - b.t0)
    .forEach((segment) => items.push({ at: segment.t0, order: 2, row: { kind: 'segment', key: segment.seg_id, segment } }));
  if (clip) {
    clip.gaps.forEach((g, i) =>
      items.push({ at: g.at_ms, order: 0, row: { kind: 'gap', key: `gap-${i}-${g.at_ms}`, at_ms: g.at_ms, duration_ms: g.duration_ms } }),
    );
    items.push({ at: clip.detected_at_ms, order: 1, row: { kind: 'detection', key: 'detection', at_ms: clip.detected_at_ms } });
  }
  return items.sort((a, b) => a.at - b.at || a.order - b.order).map((m) => m.row);
}
