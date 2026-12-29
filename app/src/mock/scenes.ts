/**
 * Scene presets for the mock bridge: `?scene=<name>[,<name>…]` jumps straight to a state
 * (screenshots, manual review). Unknown names are ignored.
 */
import type { JobView, RecordingPermission } from '../shared/contract';
import type { MockState } from './backend';
import { liveNoteParts, withDozed, type MockNote } from './data';

export interface SceneHelpers {
  perf(): number;
  resumeEscalation(alreadyMs: number): void;
  setDevicesForSession(): void;
  startJobTimers(): void;
}

export const SCENES = [
  'idle',
  'first-run',
  'no-baseline',
  'no-keys',
  'calibration-fail',
  'monitoring',
  'detect-only',
  'suspect',
  'unrecognized',
  'away',
  'alerting',
  'overlay',
  'paused',
  'rest',
  'sleep',
  'device-error',
  'recovery',
  'notes-empty',
  'history-empty',
  'errors',
  'storage-blocked',
  'backend-down',
  'dev',
] as const;

function openSession(state: MockState, h: SceneHelpers, recording: RecordingPermission = 'permitted', external = true): void {
  if (state.session) return;
  const record = state.sessions.find((s) => s.sid === 'ses-today');
  const started = record ? new Date(record.started_utc) : new Date(Date.now() - 50 * 60_000);
  if (record) {
    record.status = 'active';
    record.ended_utc = null;
    record.recording = recording;
    const last = record.intervals[record.intervals.length - 1];
    if (last) last.end_utc = null;
  }
  state.session = {
    sid: record?.sid ?? 'ses-today',
    started,
    baseMs: 47 * 60_000 + 12_000,
    openedAt: h.perf(),
    recording,
    external_summary: recording === 'permitted' && external,
    pause_reason: null,
    event_count: record?.event_count ?? 0,
    dozed: [],
  };
  state.phase = 'MONITORING';
  h.setDevicesForSession();
}

function openEvent(state: MockState, h: SceneHelpers, elapsedMs: number): void {
  openSession(state, h);
  const s = state.session!;
  s.event_count += 1;
  state.event = {
    eid: 'ev-live',
    detected: new Date(Date.now() - elapsedMs),
    at: h.perf(),
    baseElapsed: elapsedMs,
    reason: 'eye_closure',
    stages: {
      mobile_1: 'requested',
      mobile_2: elapsedMs >= 10_000 ? 'requested' : 'scheduled',
      pc: elapsedMs >= 20_000 ? 'shown' : 'scheduled',
    },
    pc_alert: elapsedMs >= 20_000,
  };
  state.phase = 'ALERTING';
  state.dev.scenario = 'eyes_closed';
}

function pause(state: MockState, h: SceneHelpers, reason: 'user' | 'no_response' | 'sleep'): void {
  openSession(state, h);
  const s = state.session!;
  s.openedAt = null;
  s.pause_reason = reason;
  state.phase = 'PAUSED';
  h.setDevicesForSession();
  if (reason === 'no_response') state.notice = { code: 'rest_recommended', since_utc: new Date().toISOString() };
  if (reason === 'sleep') state.notice = { code: 'paused_by_sleep', since_utc: new Date().toISOString() };
}

function job(jid: string, sid: string, over: Partial<JobView>): JobView {
  return {
    jid,
    sid,
    phase: 'PENDING',
    failed_stage: null,
    attempt: 1,
    revision: 1,
    error_code: null,
    retry_at_utc: null,
    variant: null,
    updated_utc: new Date().toISOString(),
    ...over,
  };
}

function pendingNote(sid: string, title: string, minutesAgo: number, j: JobView, withTranscript: boolean): MockNote {
  const ended = new Date(Date.now() - minutesAgo * 60_000);
  const parts = liveNoteParts(sid);
  const dozed = [
    {
      eid: `ev-${sid}`,
      t0: 20_000,
      t1: 52_000,
      detected_utc: new Date(ended.getTime() - 180_000).toISOString(),
      closed_utc: new Date(ended.getTime() - 150_000).toISOString(),
      reason: 'eye_closure' as const,
      reaction: 'direct' as const,
    },
  ];
  return {
    sid,
    title,
    started_utc: new Date(ended.getTime() - 205_000).toISOString(),
    ended_utc: ended.toISOString(),
    duration_ms: 205_000,
    status: j.phase === 'FAILED' ? 'failed' : 'processing',
    variant: null,
    seen: true,
    dozed_count: dozed.length,
    job: j,
    model: null,
    clip: {
      cid: `clip-${sid}`,
      duration_ms: 205_000,
      start_utc: new Date(ended.getTime() - 205_000).toISOString(),
      gaps: [],
      partial: false,
      audio_url: '',
    },
    dozed,
    segments: withTranscript ? withDozed(parts.segments, dozed) : [],
    note: null,
    hidden_count: 0,
    _speech: parts.speech,
  };
}

export function applyScene(sceneParam: string, state: MockState, h: SceneHelpers): void {
  const names = sceneParam
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  for (const name of names) {
    switch (name) {
      case 'first-run':
        state.setup = { ...state.setup, onboarded: false, mobile_check: 'untested', stt_model: 'missing' };
        state.calibration = { ...state.calibration, has_baseline: false, calibrated_utc: null, device_name: null };
        state.secrets = { pushover_user_key: null, pushover_app_token: null, openai_api_key: null };
        state.notes = [];
        state.sessions = [];
        state.storage.used_bytes = 0;
        break;
      case 'no-baseline':
        state.calibration = { ...state.calibration, has_baseline: false, calibrated_utc: null, device_name: null };
        break;
      case 'no-keys':
        state.secrets = { pushover_user_key: null, pushover_app_token: null, openai_api_key: null };
        state.setup.mobile_check = 'untested';
        break;
      case 'calibration-fail':
        state.calOutcome = { ok: false, valid_ratio: 0.71 };
        break;
      case 'monitoring':
        openSession(state, h);
        break;
      case 'detect-only':
        openSession(state, h, 'unknown', false);
        break;
      case 'suspect':
        openSession(state, h);
        state.detection = { level: 'suspect', face: 'ok', hold: null };
        break;
      case 'unrecognized':
        openSession(state, h);
        state.detection = { level: 'normal', face: 'unrecognized', hold: null };
        break;
      case 'away':
        openSession(state, h);
        state.detection = { level: 'normal', face: 'away', hold: null };
        break;
      case 'alerting':
        openEvent(state, h, 12_400);
        break;
      case 'overlay':
        openEvent(state, h, 24_000);
        break;
      case 'paused':
        pause(state, h, 'user');
        break;
      case 'rest':
        pause(state, h, 'no_response');
        break;
      case 'sleep':
        pause(state, h, 'sleep');
        break;
      case 'device-error':
        openSession(state, h);
        state.session!.openedAt = null;
        state.session!.pause_reason = 'device';
        state.phase = 'DEVICE_ERROR';
        state.cameraGone = true;
        state.camera = { state: 'error', name: 'ASUS FHD webcam', reason: 'disconnected' };
        state.mic = { state: 'off', name: state.mic.name, reason: 'paused' };
        state.errors.push({ code: 'camera_disconnected', since_utc: new Date(Date.now() - 40_000).toISOString(), detail: null });
        break;
      case 'recovery': {
        openSession(state, h);
        const j1 = job('job-r1', 'ses-r1', { phase: 'TRANSCRIBING' });
        const j2 = job('job-r2', 'ses-r2', { phase: 'PENDING' });
        const j3 = job('job-r3', 'ses-r3', { phase: 'FAILED', failed_stage: 'SUMMARIZING', error_code: 'summary_auth' });
        const j4 = job('job-r4', 'ses-r4', {
          phase: 'FAILED',
          failed_stage: 'SUMMARIZING',
          error_code: 'summary_rate_limited',
          attempt: 2,
          retry_at_utc: new Date(Date.now() + 30_000).toISOString(),
        });
        state.jobs.push(j1, j2, j3, j4);
        state.notes.unshift(
          pendingNote('ses-r1', '처리 중인 강의', 3, j1, false),
          pendingNote('ses-r2', '처리 대기 중인 강의', 1, j2, false),
          pendingNote('ses-r3', '이펙트 클린업과 경쟁 상태', 18, j3, true),
          pendingNote('ses-r4', '이펙트 클린업과 경쟁 상태', 9, j4, true),
        );
        state.errors.push({ code: 'summary_auth', since_utc: new Date(Date.now() - 17 * 60_000).toISOString(), detail: 'HTTP 401' });
        break;
      }
      case 'notes-empty':
        state.notes = [];
        break;
      case 'history-empty':
        state.notes = [];
        state.sessions = [];
        break;
      case 'errors':
        state.errors.push(
          { code: 'push_auth', since_utc: new Date(Date.now() - 12 * 60_000).toISOString(), detail: 'HTTP 401' },
          { code: 'mic_disconnected', since_utc: new Date(Date.now() - 4 * 60_000).toISOString(), detail: null },
          { code: 'storage_blocked', since_utc: new Date(Date.now() - 30 * 60_000).toISOString(), detail: 'quota' },
          { code: 'crash_recovered', since_utc: new Date(Date.now() - 55 * 60_000).toISOString(), detail: null },
        );
        state.storage = { ...state.storage, used_bytes: 2 * 1024 ** 3, blocked: true, reason: 'quota' };
        state.notice = { code: 'recovered_from_crash', since_utc: new Date(Date.now() - 55 * 60_000).toISOString() };
        break;
      case 'storage-blocked':
        state.storage = { ...state.storage, used_bytes: 2 * 1024 ** 3, blocked: true, reason: 'quota' };
        state.errors.push({ code: 'storage_blocked', since_utc: new Date().toISOString(), detail: 'quota' });
        break;
      case 'backend-down':
        openSession(state, h);
        state.backendDown = true;
        break;
      case 'dev':
        state.build = 'dev';
        state.dev = { enabled: true, sim_camera: true, sim_mic: true, api_stub: true, scenario: 'awake' };
        break;
      default:
        break;
    }
  }
}
