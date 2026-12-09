import { describe, expect, it } from 'vitest';
import type { JobView } from '../shared/contract';
import { deriveJobSteps, isActiveJob, jobHeadline, jobsSignature } from './jobs';

type Probe = Pick<JobView, 'phase' | 'failed_stage' | 'variant'>;
const states = (job: Probe) => Object.fromEntries(deriveJobSteps(job).map((s) => [s.key, s.state]));

describe('recovery step derivation (S10)', () => {
  it('shows a sealed clip and waiting steps while pending', () => {
    expect(states({ phase: 'PENDING', failed_stage: null, variant: null })).toEqual({
      seal: 'done',
      transcribe: 'waiting',
      summarize: 'waiting',
      note: 'waiting',
    });
  });

  it('marks exactly one current step while running', () => {
    expect(states({ phase: 'TRANSCRIBING', failed_stage: null, variant: null })).toEqual({
      seal: 'done',
      transcribe: 'current',
      summarize: 'waiting',
      note: 'waiting',
    });
    expect(states({ phase: 'SUMMARIZING', failed_stage: null, variant: null })).toEqual({
      seal: 'done',
      transcribe: 'done',
      summarize: 'current',
      note: 'waiting',
    });
  });

  it('completes every step for a full note', () => {
    expect(states({ phase: 'COMPLETED', failed_stage: null, variant: 'full' })).toEqual({
      seal: 'done',
      transcribe: 'done',
      summarize: 'done',
      note: 'done',
    });
  });

  it('shows the summary as skipped — not done — when it was never requested', () => {
    expect(states({ phase: 'COMPLETED', failed_stage: null, variant: 'transcript_only' }).summarize).toBe('skipped');
    expect(states({ phase: 'COMPLETED', failed_stage: null, variant: 'no_speech' }).summarize).toBe('skipped');
    expect(states({ phase: 'COMPLETED', failed_stage: null, variant: 'no_speech' }).note).toBe('done');
  });

  it('keeps the transcription checkpoint when only the summary failed', () => {
    expect(states({ phase: 'FAILED', failed_stage: 'SUMMARIZING', variant: null })).toEqual({
      seal: 'done',
      transcribe: 'done',
      summarize: 'failed',
      note: 'waiting',
    });
  });

  it('fails at transcription without touching later steps', () => {
    expect(states({ phase: 'FAILED', failed_stage: 'TRANSCRIBING', variant: null })).toEqual({
      seal: 'done',
      transcribe: 'failed',
      summarize: 'waiting',
      note: 'waiting',
    });
  });

  it('treats a queue overflow (failed while pending) as nothing having run', () => {
    expect(states({ phase: 'FAILED', failed_stage: 'PENDING', variant: null })).toEqual({
      seal: 'done',
      transcribe: 'waiting',
      summarize: 'waiting',
      note: 'waiting',
    });
  });

  it('marks unfinished steps of a cancelled job as cancelled', () => {
    expect(states({ phase: 'CANCELLED', failed_stage: null, variant: null })).toEqual({
      seal: 'done',
      transcribe: 'cancelled',
      summarize: 'cancelled',
      note: 'cancelled',
    });
  });

  it('never exposes a percentage or numeric progress', () => {
    for (const phase of ['PENDING', 'TRANSCRIBING', 'SUMMARIZING', 'COMPLETED', 'FAILED', 'CANCELLED'] as const) {
      for (const step of deriveJobSteps({ phase, failed_stage: null, variant: null })) {
        expect(Object.keys(step).sort()).toEqual(['hint', 'key', 'label', 'state']);
        expect(`${step.label}${step.hint ?? ''}`).not.toMatch(/%/);
      }
    }
  });
});

describe('job helpers', () => {
  it('knows which phases are still running', () => {
    expect(isActiveJob({ phase: 'PENDING' })).toBe(true);
    expect(isActiveJob({ phase: 'SUMMARIZING' })).toBe(true);
    expect(isActiveJob({ phase: 'FAILED' })).toBe(false);
    expect(isActiveJob({ phase: 'COMPLETED' })).toBe(false);
  });

  it('summarises a job in one line', () => {
    expect(jobHeadline({ phase: 'TRANSCRIBING', failed_stage: null, retry_at_utc: null })).toBe('로컬 전사 중');
    expect(jobHeadline({ phase: 'FAILED', failed_stage: 'SUMMARIZING', retry_at_utc: null })).toBe('요약 실패');
    expect(jobHeadline({ phase: 'FAILED', failed_stage: 'SUMMARIZING', retry_at_utc: '2026-12-09T05:00:00Z' })).toBe('자동 재시도 예정');
    expect(jobHeadline({ phase: 'FAILED', failed_stage: 'PENDING', retry_at_utc: null })).toBe('수동 재처리 필요');
  });

  it('changes its signature when a job moves', () => {
    const base: JobView = {
      jid: 'j1',
      eid: 'e1',
      phase: 'PENDING',
      failed_stage: null,
      attempt: 1,
      revision: 1,
      error_code: null,
      retry_at_utc: null,
      variant: null,
      updated_utc: '',
    };
    expect(jobsSignature([base])).not.toBe(jobsSignature([{ ...base, phase: 'TRANSCRIBING' }]));
    expect(jobsSignature([base])).toBe(jobsSignature([{ ...base, updated_utc: 'x' }]));
  });
});
