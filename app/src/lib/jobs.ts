import type { JobView } from '../shared/contract';

export type StepKey = 'seal' | 'transcribe' | 'summarize' | 'note';
export type StepState = 'done' | 'current' | 'waiting' | 'failed' | 'skipped' | 'cancelled';

export interface JobStep {
  key: StepKey;
  label: string;
  state: StepState;
  /** Short qualifier under the label. */
  hint: string | null;
}

const LABELS: Record<StepKey, string> = {
  seal: '음성 봉인',
  transcribe: '로컬 전사',
  summarize: '요약',
  note: '노트',
};

/**
 * S10 step list. A job only exists after the clip was sealed, so `seal` is always done.
 * No percentages: a step is done, current, waiting, failed, skipped or cancelled — nothing else.
 */
export function deriveJobSteps(job: Pick<JobView, 'phase' | 'failed_stage' | 'variant'>): JobStep[] {
  let transcribe: StepState = 'waiting';
  let summarize: StepState = 'waiting';
  let note: StepState = 'waiting';
  let summarizeHint: string | null = null;
  let transcribeHint: string | null = '원음은 PC 밖으로 나가지 않습니다';

  switch (job.phase) {
    case 'PENDING':
      break;
    case 'TRANSCRIBING':
      transcribe = 'current';
      break;
    case 'SUMMARIZING':
      transcribe = 'done';
      summarize = 'current';
      summarizeHint = '허가된 전사 텍스트와 구간 ID만 보냅니다';
      break;
    case 'COMPLETED':
      transcribe = 'done';
      note = 'done';
      if (job.variant === 'transcript_only') {
        summarize = 'skipped';
        summarizeHint = '외부 요약 미허가 — 원문만 제공';
      } else if (job.variant === 'no_speech') {
        summarize = 'skipped';
        summarizeHint = '발화가 없어 요청하지 않음';
      } else {
        summarize = 'done';
      }
      break;
    case 'FAILED':
      if (job.failed_stage === 'SUMMARIZING') {
        transcribe = 'done';
        transcribeHint = '전사는 보존됨 — 다시 하지 않습니다';
        summarize = 'failed';
      } else if (job.failed_stage === 'TRANSCRIBING') {
        transcribe = 'failed';
      }
      // failed_stage PENDING (queue overflow): nothing ran, every later step is still waiting.
      break;
    case 'CANCELLED':
      transcribe = 'cancelled';
      summarize = 'cancelled';
      note = 'cancelled';
      break;
  }

  return [
    { key: 'seal', label: LABELS.seal, state: 'done', hint: '확정 전 구간부터 각성 확인까지' },
    { key: 'transcribe', label: LABELS.transcribe, state: transcribe, hint: transcribeHint },
    { key: 'summarize', label: LABELS.summarize, state: summarize, hint: summarizeHint },
    { key: 'note', label: LABELS.note, state: note, hint: null },
  ];
}

export const STEP_STATE_LABEL: Record<StepState, string> = {
  done: '완료',
  current: '진행 중',
  waiting: '대기',
  failed: '실패',
  skipped: '건너뜀',
  cancelled: '취소됨',
};

export function isActiveJob(job: Pick<JobView, 'phase'>): boolean {
  return job.phase === 'PENDING' || job.phase === 'TRANSCRIBING' || job.phase === 'SUMMARIZING';
}

/** One-line status for badges (S05, S11). */
export function jobHeadline(job: Pick<JobView, 'phase' | 'failed_stage' | 'retry_at_utc'>): string {
  switch (job.phase) {
    case 'PENDING':
      return '복구 대기 중';
    case 'TRANSCRIBING':
      return '로컬 전사 중';
    case 'SUMMARIZING':
      return '요약 중';
    case 'COMPLETED':
      return '노트 준비됨';
    case 'CANCELLED':
      return '취소됨';
    case 'FAILED':
      if (job.retry_at_utc) return '자동 재시도 예정';
      if (job.failed_stage === 'SUMMARIZING') return '요약 실패';
      if (job.failed_stage === 'TRANSCRIBING') return '전사 실패';
      return '수동 재처리 필요';
    default:
      return '—';
  }
}

/** Signature that changes whenever job-derived lists should be re-fetched. */
export function jobsSignature(jobs: readonly JobView[]): string {
  return jobs.map((j) => `${j.jid}:${j.phase}:${j.attempt}:${j.revision}`).join('|');
}
