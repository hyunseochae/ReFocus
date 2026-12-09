import type { SessionView } from '../shared/contract';

/**
 * Active learning time shown between two snapshots (S05).
 * The backend value is authoritative; the UI only adds the local time that passed since the
 * snapshot arrived, and only while an active interval is open and the backend is alive.
 */
export function interpolateActiveMs(
  session: Pick<SessionView, 'active_ms' | 'ticking'>,
  receivedAt: number,
  now: number,
  backendAlive = true,
): number {
  if (!session.ticking || !backendAlive) return session.active_ms;
  return session.active_ms + Math.max(0, now - receivedAt);
}

/** Same idea for any monotonic counter reported in a snapshot (event elapsed, calibration elapsed). */
export function interpolateElapsedMs(baseMs: number, receivedAt: number, now: number, running: boolean, capMs?: number): number {
  const value = running ? baseMs + Math.max(0, now - receivedAt) : baseMs;
  return capMs === undefined ? value : Math.min(capMs, value);
}

function pad2(n: number): string {
  return n < 10 ? `0${n}` : String(n);
}

/** `H:MM:SS` — the session clock. */
export function formatClock(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return `${h}:${pad2(m)}:${pad2(s)}`;
}

/** `MM:SS` (or `H:MM:SS` past an hour) — clip-relative positions. */
export function formatTimecode(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return h > 0 ? `${h}:${pad2(m)}:${pad2(s)}` : `${pad2(m)}:${pad2(s)}`;
}

/** Human duration: `35초`, `12분 5초`, `1시간 2분`. */
export function formatDuration(ms: number): string {
  const total = Math.max(0, Math.round(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return m > 0 ? `${h}시간 ${m}분` : `${h}시간`;
  if (m > 0) return s > 0 ? `${m}분 ${s}초` : `${m}분`;
  return `${s}초`;
}

export interface AwakeDisplay {
  /** Value cell text. */
  text: string;
  /** Qualifier shown next to an empty value. */
  note: string | null;
  confirmed: boolean;
}

/**
 * Detection → awake confirmation (S13). An unconfirmed reaction is NULL in the data and must
 * stay visibly empty — it is never rendered as 0 seconds.
 */
export function formatAwake(awakeMs: number | null | undefined): AwakeDisplay {
  if (awakeMs === null || awakeMs === undefined || !Number.isFinite(awakeMs)) {
    return { text: '—', note: '확인되지 않음', confirmed: false };
  }
  return { text: formatDuration(awakeMs), note: null, confirmed: true };
}

const WEEKDAYS = ['일', '월', '화', '수', '목', '금', '토'] as const;

function toDate(utc: string | null | undefined): Date | null {
  if (!utc) return null;
  const d = new Date(utc);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** Local `14:20:35`. */
export function formatTime(utc: string | null | undefined, withSeconds = true): string {
  const d = toDate(utc);
  if (!d) return '—';
  const base = `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  return withSeconds ? `${base}:${pad2(d.getSeconds())}` : base;
}

/** Local `2026.12.09 (수)`. */
export function formatDate(utc: string | null | undefined): string {
  const d = toDate(utc);
  if (!d) return '—';
  return `${d.getFullYear()}.${pad2(d.getMonth() + 1)}.${pad2(d.getDate())} (${WEEKDAYS[d.getDay()]})`;
}

export function formatDateTime(utc: string | null | undefined, withSeconds = false): string {
  const d = toDate(utc);
  if (!d) return '—';
  return `${formatDate(utc)} ${formatTime(utc, withSeconds)}`;
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 MB';
  const gb = bytes / 1024 ** 3;
  if (gb >= 1) return `${gb.toFixed(gb >= 10 ? 0 : 1)} GB`;
  const mb = bytes / 1024 ** 2;
  if (mb >= 1) return `${mb.toFixed(mb >= 100 ? 0 : 1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

/**
 * Floors instead of rounding: a 79.6 % valid ratio is rejected by the 80 % rule (FR-10)
 * and must not be displayed as "80%".
 */
export function formatPercent(ratio: number | null | undefined): string {
  if (ratio === null || ratio === undefined || !Number.isFinite(ratio)) return '—';
  return `${Math.floor(ratio * 100 + 1e-9)}%`;
}
