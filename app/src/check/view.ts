/**
 * Detection check window — pure view logic (no React, no DOM), so the wording and the
 * priority of what is shown can be tested on their own.
 *
 * Wording rule, same as the rest of the app: a face that cannot be observed is "판정 보류",
 * never drowsiness; labels describe observed signs, not sleep.
 */
import type { CheckFrame, DrowsinessReason, PreviewFrame } from '../shared/contract';
import { previewReasonCopy, type Tone } from '../lib/copy';

/** A preview frame that carries the detector's judgement. */
export type CheckedFrame = PreviewFrame & { check: CheckFrame };

export function isChecked(frame: PreviewFrame | null | undefined): frame is CheckedFrame {
  return !!frame && !!frame.check;
}

export const REASON_LABEL: Record<DrowsinessReason, string> = {
  eye_closure: '눈 감김 지속',
  nod_pattern: '반복 감김 + 고개 떨굼',
  head_down: '고개 숙임 지속',
};

export function seconds(ms: number, digits = 1): string {
  return (Math.max(0, ms) / 1000).toFixed(digits);
}

export function signedDeg(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—';
  const rounded = Math.round(value * 10) / 10;
  return `${rounded > 0 ? '+' : ''}${rounded.toFixed(1)}°`;
}

export interface CheckStatus {
  tone: Tone;
  label: string;
  detail: string;
}

/** A confirmation that happened a moment ago; shown for a few seconds so it is not missed. */
export interface Flash {
  reason: DrowsinessReason | null;
  mode: CheckFrame['mode'];
}

/**
 * What the window says about the current frame. Order matters: a just-confirmed sign first,
 * then everything that holds judgement, then the closure being counted. Since DEC-054 one
 * thing is confirmed — the signs of sleep adding up to `limits.confirm_ms` — and the texts
 * say how far that count has come.
 */
export function deriveCheckStatus(frame: CheckedFrame, flash: Flash | null): CheckStatus {
  const c = frame.check;
  const lim = c.limits;
  if (flash) {
    const what = flash.reason ? REASON_LABEL[flash.reason] : '졸음 징후';
    return {
      tone: 'error',
      label: `졸음 징후 확정 · ${what}`,
      detail:
        flash.mode === 'dry_run'
          ? '시험 모드라 알림은 보내지 않았습니다. 실제 세션이었다면 지금 휴대폰 알림이 나갑니다.'
          : '실제 세션입니다. 알림 단계를 시작했습니다.',
    };
  }
  if (c.event_open) {
    return { tone: 'warning', label: '알림 진행 중', detail: '각성 확인을 기다립니다. 눈을 뜨고 3초 있거나 메인 창에서 확인하세요.' };
  }
  if (c.face === 'away') {
    return { tone: 'neutral', label: '자리 비움 가능', detail: '15초 넘게 얼굴이 보이지 않습니다. 졸음으로 세지 않습니다.' };
  }
  if (c.face === 'unrecognized') {
    return { tone: 'warning', label: '얼굴 미인식', detail: '2초 넘게 얼굴을 찾지 못했습니다. 졸음으로 세지 않습니다.' };
  }
  if (c.hold === 'turned') {
    return { tone: 'neutral', label: '옆을 보는 중', detail: `좌우로 ${lim.turned_yaw_deg}° 넘게 돌려 눈을 판정하지 않습니다.` };
  }
  if (!frame.valid) {
    return { tone: 'warning', label: '인식 불안정', detail: previewReasonCopy(frame.reason) };
  }
  if (c.hold === 'typing') {
    return {
      tone: 'success',
      label: '작업 중',
      detail: `키보드·마우스를 쓴 지 ${seconds(lim.input_active_ms, 0)}초가 안 돼, 닫혀 보이는 눈을 세지 않습니다.`,
    };
  }
  if (c.hold === 'looking_down') {
    return {
      tone: 'neutral',
      label: '아래를 보는 중',
      detail: `고개가 기준보다 ${lim.head_low_deg}° 넘게 숙여져 눈이 보이지 않습니다. 입력 없이 이대로 ${seconds(lim.confirm_ms, 0)}초 이어지면 알립니다 (지금 ${seconds(c.asleep_ms, 0)}초).`,
    };
  }
  if (c.level === 'suspect') {
    return {
      tone: 'warning',
      label: '졸음 의심',
      detail: `눈 감김 ${seconds(c.closed_ms)}초 — 움직임 없이 ${seconds(lim.confirm_ms, 0)}초 이어지면 확정합니다 (지금 ${seconds(c.asleep_ms, 0)}초).`,
    };
  }
  if (c.closed_ms > 0 || (frame.r !== null && frame.r < lim.close_r)) {
    return {
      tone: 'warning',
      label: '눈 감김 세는 중',
      detail: `${seconds(c.closed_ms)}초 — ${seconds(lim.suspect_ms)}초부터 의심, 움직임 없이 ${seconds(lim.confirm_ms, 0)}초 이어지면 확정합니다.`,
    };
  }
  return {
    tone: 'success',
    label: '정상 · 눈 뜸',
    detail: frame.r !== null ? `눈 뜸 비율 ${frame.r.toFixed(2)} (닫힘 기준 ${lim.close_r.toFixed(2)} 미만)` : '특이 징후가 없습니다.',
  };
}

/* ───────────── history (for the chart) ───────────── */

export type SampleState = 'open' | 'closed' | 'hold' | 'lost';

export interface Sample {
  /** performance.now() of arrival. */
  t: number;
  r: number | null;
  /** Head pitch below the open-eye pose. */
  down: number | null;
  state: SampleState;
}

export const HISTORY_MS = 60_000;

export function sampleOf(frame: CheckedFrame, t: number): Sample {
  const c = frame.check;
  let state: SampleState = 'open';
  if (c.hold !== null) state = 'hold';
  else if (!frame.valid || c.face !== 'ok') state = 'lost';
  else if (c.closed_ms > 0) state = 'closed';
  return { t, r: frame.r, down: c.pitch_down_deg, state };
}

/** Appends in place and drops what is older than the chart shows. */
export function pushSample(history: Sample[], sample: Sample): void {
  history.push(sample);
  const horizon = sample.t - HISTORY_MS;
  let drop = 0;
  while (drop < history.length && history[drop]!.t < horizon) drop += 1;
  if (drop > 0) history.splice(0, drop);
}

/* ───────────── confirmation log ───────────── */

export interface Confirmation {
  id: number;
  /** Wall clock, for display only. */
  at: Date;
  reason: DrowsinessReason | null;
  mode: CheckFrame['mode'];
  /** Values on the frame that carried the confirmation — what the detector saw at that moment. */
  r: number | null;
  down: number | null;
  yaw: number | null;
}

/**
 * The stream is throttled, so a confirmation is read off the counter, not a per-frame flag.
 * Returns how many new confirmations this frame carries (0 on the first frame or after a reset).
 */
export function newConfirmations(previous: number | null, current: number): number {
  if (previous === null || current <= previous) return 0;
  return current - previous;
}
