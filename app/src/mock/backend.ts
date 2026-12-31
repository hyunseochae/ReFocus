/**
 * In-browser stand-in for Electron main + FastAPI, used only by `vite` dev preview.
 * It implements the `Bridge` contract with a small state machine so every screen can be
 * exercised without devices. It is not a specification of backend behaviour.
 */
import type {
  AlertStage,
  AlertStageStatus,
  AppError,
  Bridge,
  BridgeError,
  BridgeEvents,
  CalibrationView,
  DozedRange,
  CommandName,
  Commands,
  DetectionView,
  DeviceStatus,
  DevScenario,
  DevStatus,
  EventRecord,
  JobView,
  MobileCheck,
  NoteListItem,
  Notice,
  Phase,
  PreviewFrame,
  RecordingPermission,
  SecretName,
  SessionDetail,
  SessionView,
  Settings,
  SetupView,
  Snapshot,
  StorageView,
} from '../shared/contract';
import { CONTRACT_VERSION, READ_AWAY_ERRORS } from '../shared/contract';
import { mockAudioUrl } from './audio';
import { createSeed, liveNoteParts, type MockNote, withDozed } from './data';
import { applyScene } from './scenes';

export interface MockSession {
  sid: string;
  started: Date;
  baseMs: number;
  /** perf timestamp of the open interval, or null while paused. */
  openedAt: number | null;
  recording: RecordingPermission;
  external_summary: boolean;
  pause_reason: SessionView['pause_reason'];
  event_count: number;
  /** Where the user dozed so far, as positions in the session's recording (DEC-048). */
  dozed: DozedRange[];
}

export interface MockEvent {
  eid: string;
  detected: Date;
  at: number;
  baseElapsed: number;
  reason: 'eye_closure' | 'nod_pattern';
  stages: Record<AlertStage, AlertStageStatus>;
  pc_alert: boolean;
}

export interface MockState {
  build: 'dev' | 'release';
  phase: Phase;
  session: MockSession | null;
  camera: DeviceStatus;
  mic: DeviceStatus;
  detection: DetectionView;
  event: MockEvent | null;
  jobs: JobView[];
  calibration: CalibrationView;
  calStartedAt: number | null;
  /** Result the next calibration run will produce. */
  calOutcome: { ok: boolean; valid_ratio: number };
  setup: SetupView;
  storage: StorageView;
  notice: Notice | null;
  errors: AppError[];
  settings: Settings;
  secrets: Record<SecretName, string | null>;
  notes: MockNote[];
  sessions: SessionDetail[];
  dev: DevStatus;
  backendDown: boolean;
  cameraGone: boolean;
}

export interface MockOptions {
  scene: string;
  /** Speeds up mock timers (calibration, escalation, jobs) for screenshots. */
  speed: number;
  role: 'main' | 'overlay' | 'check';
}

const CAMERA_NAME = 'ASUS FHD webcam';
const MIC_NAME = '마이크 배열 (Realtek(R) Audio)';

function mask(value: string | null): string | null {
  if (!value) return null;
  return `••••••••${value.slice(-4)}`;
}

function reject(status: number, code: string, message?: string): never {
  const err: BridgeError = { status, code, message };
  throw err;
}

/** Synthetic face landmarks (normalised, mirrored): two eye contours first, then the rest. */
function facePoints(t: number, openness: number, jitter: number): { points: number[]; eyes: [number, number][] } {
  const pts: number[] = [];
  const cx = 0.5 + Math.sin(t / 1900) * 0.006;
  const cy = 0.47 + Math.cos(t / 2300) * 0.005;
  const j = () => (Math.random() - 0.5) * jitter;
  const ellipse = (x: number, y: number, rx: number, ry: number, n: number, from = 0, to = Math.PI * 2) => {
    for (let i = 0; i < n; i += 1) {
      const a = from + ((to - from) * i) / (to === Math.PI * 2 ? n : n - 1);
      pts.push(x + Math.cos(a) * rx + j(), y + Math.sin(a) * ry + j());
    }
  };
  const eyeRy = 0.004 + 0.02 * openness;
  ellipse(cx - 0.062, cy - 0.05, 0.033, eyeRy, 12);
  ellipse(cx + 0.062, cy - 0.05, 0.033, eyeRy, 12);
  const eyes: [number, number][] = [
    [0, 12],
    [12, 24],
  ];
  ellipse(cx, cy, 0.152, 0.262, 40); // face oval
  ellipse(cx - 0.062, cy - 0.108, 0.045, 0.02, 7, Math.PI * 1.1, Math.PI * 1.9); // brows
  ellipse(cx + 0.062, cy - 0.108, 0.045, 0.02, 7, Math.PI * 1.1, Math.PI * 1.9);
  for (let i = 0; i < 6; i += 1) pts.push(cx + j(), cy - 0.04 + i * 0.016 + j()); // nose bridge
  ellipse(cx, cy + 0.052, 0.03, 0.012, 7, 0, Math.PI); // nose base
  ellipse(cx, cy + 0.128, 0.055, 0.02, 16); // mouth
  // sparse inner mesh
  for (let row = -4; row <= 5; row += 1) {
    for (let col = -3; col <= 3; col += 1) {
      const x = col * 0.04 + (row % 2 === 0 ? 0 : 0.02);
      const y = row * 0.045;
      if ((x / 0.14) ** 2 + (y / 0.24) ** 2 < 1) pts.push(cx + x + j(), cy + y + j());
    }
  }
  return { points: pts, eyes };
}

export function createMockBridge(opts: MockOptions): Bridge {
  const speed = Math.max(0.1, opts.speed);
  const listeners: { [E in keyof BridgeEvents]: Set<(p: BridgeEvents[E]) => void> } = {
    snapshot: new Set(),
    preview: new Set(),
    backend: new Set(),
    navigate: new Set(),
  };
  const perf = () => performance.now();
  const after = (ms: number, fn: () => void) => window.setTimeout(fn, ms / speed);
  const seed = createSeed(new Date());
  let seq = 0;
  let counter = 0;
  const uid = (p: string) => `${p}-${Date.now().toString(36)}-${(counter += 1)}`;

  const state: MockState = {
    build: 'release',
    phase: 'IDLE',
    session: null,
    camera: { state: 'off', name: CAMERA_NAME, reason: null },
    mic: { state: 'off', name: MIC_NAME, reason: null },
    detection: { level: 'normal', face: 'ok', hold: null },
    event: null,
    jobs: [],
    calibration: {
      has_baseline: true,
      device_name: CAMERA_NAME,
      calibrated_utc: new Date(Date.now() - 3 * 86_400_000).toISOString(),
      running: false,
      step: null,
      elapsed_ms: 0,
      valid_ratio: null,
      last_result: null,
    },
    calStartedAt: null,
    calOutcome: { ok: true, valid_ratio: 0.93 },
    setup: { onboarded: true, pushover_configured: true, openai_configured: true, mobile_check: 'observed_ok', stt_model: 'ready' },
    storage: { used_bytes: 412 * 1024 ** 2, quota_bytes: 2 * 1024 ** 3, free_bytes: 382 * 1024 ** 3, blocked: false, reason: null },
    notice: null,
    errors: [],
    settings: {
      sensitivity: 'standard',
      retention_days: 7,
      prevent_sleep: false,
      camera_id: null,
      mic_id: null,
      summary_model: 'gpt-6.1-terra',
      monthly_budget_usd: 3,
      lcd_flip: false,
      lcd_design: 'round',
    },
    secrets: { pushover_user_key: 'u1mockmockmock3fK2', pushover_app_token: 'a1mockmockmock9QxT', openai_api_key: 'sk-mockmockmockW7pd' },
    notes: seed.notes,
    sessions: seed.sessions,
    dev: { enabled: false, sim_camera: false, sim_mic: false, api_stub: false, scenario: 'awake' },
    backendDown: false,
    cameraGone: false,
  };

  function emit<E extends keyof BridgeEvents>(event: E, payload: BridgeEvents[E]): void {
    listeners[event].forEach((l) => l(payload));
  }

  function activeMs(s: MockSession): number {
    return s.baseMs + (s.openedAt === null ? 0 : perf() - s.openedAt);
  }

  function snapshot(): Snapshot {
    const s = state.session;
    const e = state.event;
    const cal = state.calibration;
    const calElapsed = state.calStartedAt === null ? cal.elapsed_ms : Math.min(20_000, (perf() - state.calStartedAt) * speed);
    return {
      version: CONTRACT_VERSION,
      seq,
      build: state.build,
      phase: state.phase,
      session: s
        ? {
            sid: s.sid,
            started_utc: s.started.toISOString(),
            active_ms: Math.round(activeMs(s)),
            ticking: s.openedAt !== null,
            recording: s.recording,
            external_summary: s.external_summary,
            pause_reason: s.pause_reason,
            event_count: s.event_count,
            recorded_ms: s.recording === 'permitted' ? Math.round(activeMs(s)) : null,
          }
        : null,
      devices: { camera: { ...state.camera }, mic: { ...state.mic } },
      detection: { ...state.detection },
      event: e
        ? {
            eid: e.eid,
            detected_utc: e.detected.toISOString(),
            elapsed_ms: Math.round(Math.min(60_000, e.baseElapsed + (perf() - e.at) * speed)),
            reason: e.reason,
            stages: { ...e.stages },
            pc_alert: e.pc_alert,
          }
        : null,
      jobs: state.jobs.map((j) => ({ ...j })),
      calibration: { ...cal, elapsed_ms: Math.round(calElapsed) },
      setup: { ...state.setup },
      storage: { ...state.storage },
      unseen_notes: state.notes.filter((n) => !n.seen && n.status === 'ready').length,
      notice: state.notice,
      errors: state.errors.map((x) => ({ ...x })),
    };
  }

  function commit(): Snapshot {
    seq += 1;
    const snap = snapshot();
    emit('snapshot', snap);
    return snap;
  }

  /* ── session ── */

  function sessionDetail(sid: string): SessionDetail | undefined {
    return state.sessions.find((x) => x.sid === sid);
  }

  function syncSessionRecord(): void {
    const s = state.session;
    if (!s) return;
    const d = sessionDetail(s.sid);
    if (!d) return;
    d.active_ms = Math.round(activeMs(s));
    d.event_count = s.event_count;
    d.recording = s.recording;
  }

  function openInterval(s: MockSession): void {
    s.openedAt = perf();
    sessionDetail(s.sid)?.intervals.push({ begin_utc: new Date().toISOString(), end_utc: null, duration_ms: 0 });
  }

  function closeInterval(s: MockSession): void {
    if (s.openedAt === null) return;
    const span = perf() - s.openedAt;
    s.baseMs += span;
    s.openedAt = null;
    const d = sessionDetail(s.sid);
    const last = d?.intervals[d.intervals.length - 1];
    if (last && last.end_utc === null) {
      last.end_utc = new Date().toISOString();
      last.duration_ms = Math.round(span);
    }
    syncSessionRecord();
  }

  function setDevicesForSession(): void {
    const s = state.session;
    if (!s || s.openedAt === null) {
      state.camera = { state: 'off', name: CAMERA_NAME, reason: s ? 'paused' : null };
      state.mic = { state: 'off', name: MIC_NAME, reason: s ? 'paused' : null };
      return;
    }
    state.camera = { state: 'on', name: CAMERA_NAME, reason: null };
    state.mic =
      s.recording === 'permitted'
        ? state.storage.blocked
          ? { state: 'off', name: MIC_NAME, reason: 'storage_blocked' }
          : { state: 'on', name: MIC_NAME, reason: null }
        : { state: 'off', name: MIC_NAME, reason: 'no_consent' };
  }

  /* ── events ── */

  let eventTimers: number[] = [];
  let scenarioTimers: number[] = [];
  const clearAll = (timers: number[]) => {
    timers.forEach((t) => window.clearTimeout(t));
    timers.length = 0;
  };

  const drowsyEvidence = () => state.dev.scenario === 'eyes_closed';

  function confirmDrowsiness(reason: 'eye_closure' | 'nod_pattern'): void {
    const s = state.session;
    if (!s || state.event || state.phase !== 'MONITORING') return;
    s.event_count += 1;
    state.event = {
      eid: uid('ev'),
      detected: new Date(),
      at: perf(),
      baseElapsed: 0,
      reason,
      stages: { mobile_1: state.setup.pushover_configured ? 'requested' : 'skipped', mobile_2: 'scheduled', pc: 'scheduled' },
      pc_alert: false,
    };
    state.phase = 'ALERTING';
    state.detection = { level: 'normal', face: 'ok', hold: null };
    syncSessionRecord();
    commit();
    scheduleEscalation(0);
  }

  function scheduleEscalation(alreadyMs: number): void {
    clearAll(eventTimers);
    const at = (ms: number, fn: () => void) => {
      if (ms > alreadyMs) eventTimers.push(after(ms - alreadyMs, fn));
    };
    at(10_000, () => {
      if (!state.event) return;
      state.event.stages.mobile_2 = drowsyEvidence() ? (state.setup.pushover_configured ? 'requested' : 'skipped') : 'held';
      commit();
    });
    at(20_000, () => {
      if (!state.event) return;
      if (drowsyEvidence()) {
        state.event.stages.pc = 'shown';
        state.event.pc_alert = true;
      } else {
        state.event.stages.pc = 'held';
      }
      commit();
    });
    at(60_000, () => closeEvent(null));
  }

  function closeEvent(reaction: EventRecord['reaction']): void {
    const e = state.event;
    const s = state.session;
    if (!e || !s) return;
    clearAll(eventTimers);
    const elapsed = Math.min(60_000, e.baseElapsed + (perf() - e.at) * speed);
    const stages: AlertStage[] = ['mobile_1', 'mobile_2', 'pc'];
    const record: EventRecord = {
      eid: e.eid,
      detected_utc: e.detected.toISOString(),
      closed_utc: new Date().toISOString(),
      reason: e.reason,
      reaction,
      awake_ms: reaction === 'direct' || reaction === 'estimated' ? Math.round(elapsed) : null,
      alerts: stages.map((stage) => {
        const st = e.stages[stage];
        const sent = st === 'requested' || st === 'shown';
        return {
          stage,
          attempted_utc: sent ? e.detected.toISOString() : null,
          provider_status: st === 'requested' ? '200' : st === 'scheduled' ? 'cancelled' : st,
        };
      }),
      incomplete: false,
      observations: 0,
    };
    // An event owns no audio: it is a mark on the session's one recording.
    if (s.recording === 'permitted' && reaction !== 'false_alarm') {
      const pos = Math.round(activeMs(s));
      s.dozed.push({
        eid: e.eid,
        t0: Math.max(0, pos - Math.round(elapsed) - 2000),
        t1: pos,
        detected_utc: record.detected_utc,
        closed_utc: record.closed_utc,
        reason: e.reason,
        reaction,
      });
    }

    sessionDetail(s.sid)?.events.push(record);
    state.event = null;
    state.detection = { level: 'normal', face: 'ok', hold: null };
    if (reaction === null) {
      // +60 s without a reaction: dismiss, pause, recommend rest.
      closeInterval(s);
      s.pause_reason = 'no_response';
      state.phase = 'PAUSED';
      state.notice = { code: 'rest_recommended', since_utc: new Date().toISOString() };
      state.dev.scenario = 'awake';
      setDevicesForSession();
    } else if (state.phase === 'ALERTING') {
      state.phase = 'MONITORING';
    }
    commit();
  }

  /* ── recovery jobs ── */

  /** Session stopped: its whole recording becomes one note, made by one job. */
  function sealSession(s: MockSession, detail: SessionDetail | undefined): void {
    if (s.recording !== 'permitted') return;
    const parts = liveNoteParts(s.sid);
    const lastSpeech = parts.segments.reduce((max, seg) => Math.max(max, seg.t1), 0);
    const durationMs = Math.max(Math.round(activeMs(s)), lastSpeech + 5000);
    const cid = uid('clip');
    const note: MockNote = {
      sid: s.sid,
      title: '처리 중인 강의',
      started_utc: s.started.toISOString(),
      ended_utc: new Date().toISOString(),
      duration_ms: durationMs,
      status: 'processing',
      variant: null,
      seen: true,
      dozed_count: s.dozed.length,
      job: null,
      model: null,
      clip: { cid, duration_ms: durationMs, start_utc: s.started.toISOString(), gaps: [], partial: false, audio_url: '' },
      dozed: s.dozed.map((r) => ({ ...r })),
      segments: [],
      note: null,
      hidden_count: 0,
      _speech: parts.speech,
      _summary: s.external_summary,
    };
    state.notes.unshift(note);
    if (detail) {
      detail.has_note = true;
      detail.clip = { cid, duration_ms: durationMs, partial: false };
    }
    startJob(note, detail);
  }

  function startJob(note: MockNote, detail: SessionDetail | undefined): void {
    const job: JobView = {
      jid: uid('job'),
      sid: note.sid,
      phase: 'PENDING',
      failed_stage: null,
      attempt: 1,
      revision: 1,
      error_code: null,
      retry_at_utc: null,
      variant: null,
      updated_utc: new Date().toISOString(),
    };
    state.jobs.push(job);
    note.job = job;
    if (detail) detail.job = job;
    runJob(job, 'TRANSCRIBING');
  }

  function runJob(job: JobView, from: 'TRANSCRIBING' | 'SUMMARIZING'): void {
    const note = state.notes.find((n) => n.sid === job.sid);
    const touch = (patch: Partial<JobView>) => {
      Object.assign(job, patch, { updated_utc: new Date().toISOString() });
      commit();
    };
    const finish = (variant: 'full' | 'transcript_only') => {
      const parts = liveNoteParts(job.sid);
      if (note) {
        note.segments = withDozed(parts.segments, note.dozed);
        note.note = variant === 'full' ? parts.note : null;
        note.model = variant === 'full' ? state.settings.summary_model : null;
        note.variant = variant;
        note.status = 'ready';
        note.title = '이펙트 클린업과 경쟁 상태';
        note.seen = false;
        note.job = null;
      }
      state.jobs = state.jobs.filter((j) => j.jid !== job.jid);
      Object.assign(job, { phase: 'COMPLETED', variant, updated_utc: new Date().toISOString() });
      for (const s of state.sessions) if (s.sid === job.sid) s.job = { ...job, phase: 'COMPLETED', variant };
      commit();
    };
    const summarize = () => {
      // Consent is re-checked right before sending (FR-27).
      const consent = note?._summary ?? true;
      if (!consent) return finish('transcript_only');
      if (!state.setup.openai_configured) {
        if (note) {
          note.segments = withDozed(liveNoteParts(job.sid).segments, note.dozed);
          note.status = 'failed';
        }
        return touch({ phase: 'FAILED', failed_stage: 'SUMMARIZING', error_code: 'summary_auth' });
      }
      touch({ phase: 'SUMMARIZING', failed_stage: null, error_code: null });
      after(4000, () => finish('full'));
    };
    if (from === 'SUMMARIZING') {
      after(600, summarize);
      return;
    }
    after(1500, () => touch({ phase: 'TRANSCRIBING', failed_stage: null, error_code: null }));
    after(6500, summarize);
  }

  /* ── calibration ── */

  let previewTimer = 0;
  let calTimer = 0;

  function startPreview(checking = false): void {
    window.clearInterval(previewTimer);
    const t0 = perf();
    previewTimer = window.setInterval(() => {
      const t = perf() - t0;
      const blink = t % 3400 < 160 ? 0.05 : 1;
      const unstable = !state.calOutcome.ok && t % 2600 < 900;
      const face = facePoints(t, blink, unstable ? 0.004 : 0.0012);
      const frame: PreviewFrame = {
        valid: !unstable,
        reason: unstable ? 'low_confidence' : null,
        points: face.points,
        eyes: face.eyes,
        r: blink === 1 ? 1.0 : 0.2,
        ear: blink === 1 ? 0.29 : 0.06,
        pitch_deg: Math.sin(t / 1500) * 1.5,
      };
      if (checking) {
        frame.yaw_deg = Math.sin(t / 2300) * 4;
        frame.check = {
          mode: 'dry_run',
          level: 'normal',
          face: 'ok',
          hold: null,
          closed_ms: blink === 1 ? 0 : Math.round(t % 3400),
          asleep_ms: blink === 1 ? 0 : Math.round(t % 3400),
          confirmations: 0,
          last_reason: null,
          pitch_down_deg: Math.sin(t / 1500) * 1.5,
          input_idle_ms: null,
          cooldown_ms: 0,
          event_open: false,
          sensitivity: state.settings.sensitivity,
          limits: { close_r: 0.35, open_r: 0.55, suspect_ms: 800, confirm_ms: 60_000, head_low_deg: 8, turned_yaw_deg: 40, input_active_ms: 3000 },
        };
      }
      emit('preview', frame);
    }, 110);
  }

  function stopCalibration(): void {
    window.clearInterval(previewTimer);
    window.clearInterval(calTimer);
    state.calStartedAt = null;
    state.calibration.running = false;
    state.calibration.step = null;
    if (state.phase === 'CALIBRATING') state.phase = 'IDLE';
    if (!state.session) state.camera = { state: 'off', name: CAMERA_NAME, reason: null };
  }

  /* ── commands ── */

  const ackResults = new Map<string, Snapshot>();

  const handlers: { [K in CommandName]: (payload: Commands[K][0]) => Commands[K][1] | Promise<Commands[K][1]> } = {
    'state.get': () => snapshot(),
    'onboarding.complete': () => {
      state.setup.onboarded = true;
      return commit();
    },

    'session.start': ({ recording, external_summary }) => {
      if (state.session) return snapshot();
      if (!state.calibration.has_baseline) reject(409, 'calibration_required');
      if (state.phase === 'CALIBRATING') reject(409, 'invalid_state');
      if (state.cameraGone) reject(409, 'camera_unavailable');
      const s: MockSession = {
        sid: uid('ses'),
        started: new Date(),
        baseMs: 0,
        openedAt: null,
        recording,
        external_summary: recording === 'permitted' && external_summary,
        pause_reason: null,
        event_count: 0,
        dozed: [],
      };
      state.session = s;
      state.sessions.unshift({
        sid: s.sid,
        started_utc: s.started.toISOString(),
        ended_utc: null,
        status: 'active',
        active_ms: 0,
        event_count: 0,
        recording,
        has_note: false,
        clip: null,
        job: null,
        intervals: [],
        events: [],
      });
      openInterval(s);
      state.phase = 'MONITORING';
      state.notice = null;
      setDevicesForSession();
      return commit();
    },

    'session.action': ({ action }) => {
      const s = state.session;
      if (!s) reject(409, 'invalid_state');
      if (action === 'pause') {
        if (s.openedAt === null) reject(409, 'invalid_state');
        if (state.event) closeEvent('interrupted');
        clearAll(scenarioTimers);
        closeInterval(s);
        s.pause_reason = 'user';
        state.phase = 'PAUSED';
        setDevicesForSession();
        return commit();
      }
      if (action === 'resume') {
        if (s.openedAt !== null) reject(409, 'invalid_state');
        if (state.cameraGone) reject(409, 'camera_unavailable');
        s.pause_reason = null;
        openInterval(s);
        state.phase = 'MONITORING';
        state.notice = null;
        state.errors = state.errors.filter((e) => e.code !== 'camera_disconnected');
        state.detection = { level: 'normal', face: 'ok', hold: null };
        setDevicesForSession();
        return commit();
      }
      if (state.event) closeEvent('interrupted');
      clearAll(scenarioTimers);
      closeInterval(s);
      const d = sessionDetail(s.sid);
      if (d) {
        d.status = 'stopped';
        d.ended_utc = new Date().toISOString();
      }
      sealSession(s, d);
      state.session = null;
      state.phase = 'IDLE';
      state.notice = null;
      state.dev.scenario = 'awake';
      setDevicesForSession();
      return commit();
    },

    'consent.update': ({ recording, external_summary }) => {
      const s = state.session;
      if (!s) reject(409, 'invalid_state');
      if (recording !== undefined) {
        s.recording = recording;
        if (recording !== 'permitted') s.external_summary = false;
      }
      if (external_summary !== undefined) s.external_summary = s.recording === 'permitted' && external_summary;
      setDevicesForSession();
      syncSessionRecord();
      return commit();
    },

    'event.ack': ({ eid, reason, command_id }) => {
      const prior = ackResults.get(command_id);
      if (prior) return prior;
      if (!state.event || state.event.eid !== eid) reject(404, 'not_found');
      if (reason === 'awake') closeEvent('direct');
      else if (reason === 'false_alarm') closeEvent('false_alarm');
      else {
        closeEvent('interrupted');
        const s = state.session;
        if (s) {
          closeInterval(s);
          s.pause_reason = 'user';
          state.phase = 'PAUSED';
          setDevicesForSession();
          commit();
        }
      }
      state.dev.scenario = 'awake';
      const result = snapshot();
      ackResults.set(command_id, result);
      return result;
    },

    'calibration.prepare': () => {
      if (state.session) reject(409, 'invalid_state');
      if (state.cameraGone) reject(409, 'camera_unavailable');
      window.clearInterval(calTimer);
      state.calStartedAt = null;
      state.phase = 'CALIBRATING';
      state.camera = { state: 'on', name: CAMERA_NAME, reason: null };
      state.calibration = { ...state.calibration, running: true, step: 'position', elapsed_ms: 0, valid_ratio: null };
      startPreview();
      return commit();
    },
    'calibration.start': () => {
      if (state.phase !== 'CALIBRATING') reject(409, 'invalid_state');
      state.calStartedAt = perf();
      state.calibration = { ...state.calibration, running: true, step: 'open_eyes', elapsed_ms: 0, valid_ratio: state.calOutcome.valid_ratio };
      window.clearInterval(calTimer);
      calTimer = window.setInterval(() => {
        if (state.calStartedAt === null) return;
        const elapsed = (perf() - state.calStartedAt) * speed;
        const wobble = Math.sin(elapsed / 900) * 0.015;
        state.calibration.valid_ratio = Math.max(0, Math.min(1, state.calOutcome.valid_ratio + wobble));
        state.calibration.step = elapsed >= 15_000 ? 'blink' : 'open_eyes';
        if (elapsed >= 20_000) {
          const outcome = state.calOutcome;
          state.calibration.elapsed_ms = 20_000;
          stopCalibration();
          state.calibration.valid_ratio = outcome.valid_ratio;
          state.calibration.last_result = { ok: outcome.ok, valid_ratio: outcome.valid_ratio, reason: outcome.ok ? null : 'low_valid' };
          if (outcome.ok) {
            state.calibration.has_baseline = true;
            state.calibration.calibrated_utc = new Date().toISOString();
            state.calibration.device_name = CAMERA_NAME;
          }
        }
        commit();
      }, 250);
      return commit();
    },
    'calibration.cancel': () => {
      const wasMeasuring = state.calStartedAt !== null;
      stopCalibration();
      if (wasMeasuring) state.calibration.last_result = { ok: false, valid_ratio: state.calibration.valid_ratio ?? 0, reason: 'cancelled' };
      return commit();
    },

    // Detection check: the preview shows a schematic face judged as "open". No scenario logic here —
    // the real judgement is the backend's; this only keeps the window usable in the browser preview.
    'check.start': () => {
      if (state.session) return snapshot();
      if (state.phase !== 'IDLE') reject(409, 'invalid_state');
      if (!state.calibration.has_baseline) reject(409, 'calibration_required');
      if (state.cameraGone) reject(409, 'camera_unavailable');
      state.phase = 'CHECKING';
      state.camera = { state: 'on', name: CAMERA_NAME, reason: null };
      startPreview(true);
      return commit();
    },
    'check.stop': () => {
      if (state.phase === 'CHECKING') {
        window.clearInterval(previewTimer);
        state.phase = 'IDLE';
        state.camera = { state: 'off', name: CAMERA_NAME, reason: null };
        return commit();
      }
      return snapshot();
    },

    'devices.list': () => ({
      cameras: [
        { id: 'cam-0', name: CAMERA_NAME, is_default: true },
        { id: 'cam-1', name: 'USB 외장 웹캠 (Logitech C920)', is_default: false },
      ],
      mics: [
        { id: 'mic-0', name: MIC_NAME, is_default: true },
        { id: 'mic-1', name: '헤드셋 마이크 (USB Audio)', is_default: false },
      ],
    }),
    'devices.probe_camera': () =>
      new Promise((resolve) =>
        after(700, () =>
          resolve(
            state.cameraGone
              ? { ok: false, name: null, opened: false, first_frame: false, width: null, height: null, fps: null, error: 'no_device' }
              : { ok: true, name: CAMERA_NAME, opened: true, first_frame: true, width: 640, height: 480, fps: 15.2, error: null },
          ),
        ),
      ),
    'devices.probe_mic': () =>
      new Promise((resolve) => after(900, () => resolve({ ok: true, name: MIC_NAME, native_rate: 48_000, peak_dbfs: -18.4, error: null }))),

    'mobile.test': () =>
      new Promise((resolve) =>
        after(600, () => {
          const sent_utc = new Date().toISOString();
          if (!state.setup.pushover_configured) {
            resolve({ test_id: uid('test'), sent_utc, request_ok: false, provider_status: 'not_configured', request_id: null });
            return;
          }
          state.setup.mobile_check = 'request_ok';
          commit();
          resolve({ test_id: uid('test'), sent_utc, request_ok: true, provider_status: '200', request_id: 'a3f1c2d4-mock' });
        }),
      ),
    'mobile.observe': (obs) => {
      if (obs.test_id) {
        const check: MobileCheck = obs.displayed_on === 'none' ? 'observed_not_received' : obs.vibration ? 'observed_ok' : 'observed_no_vibration';
        state.setup.mobile_check = check;
      }
      if (obs.eid) {
        for (const s of state.sessions) for (const ev of s.events) if (ev.eid === obs.eid) ev.observations += 1;
      }
      commit();
      return { ok: true };
    },

    'settings.get': () => ({ ...state.settings }),
    'settings.update': (patch) => {
      const cameraChanged = patch.camera_id !== undefined && patch.camera_id !== state.settings.camera_id;
      state.settings = { ...state.settings, ...patch };
      if (cameraChanged) {
        // A different camera invalidates the baseline (FR-08).
        state.calibration.has_baseline = false;
        state.calibration.calibrated_utc = null;
        commit();
      }
      return { ...state.settings };
    },
    'secrets.get': () => secretsView(),
    'secrets.set': ({ name, value }) => {
      state.secrets[name] = value;
      refreshConfigured();
      return secretsView();
    },
    'secrets.clear': ({ name }) => {
      state.secrets[name] = null;
      refreshConfigured();
      return secretsView();
    },

    'notes.list': () => state.notes.map(toListItem),
    'notes.get': ({ sid }) => {
      const n = state.notes.find((x) => x.sid === sid);
      if (!n) reject(404, 'not_found');
      const { _speech, _summary: _consent, ...detail } = n;
      return {
        ...detail,
        job: n.job ? { ...n.job } : null,
        clip: n.clip ? { ...n.clip, audio_url: mockAudioUrl(n.clip.cid, n.clip.duration_ms, _speech) } : null,
      };
    },
    'notes.mark_seen': ({ sid }) => {
      const n = state.notes.find((x) => x.sid === sid);
      if (n && !n.seen) {
        n.seen = true;
        commit();
      }
      return { ok: true };
    },
    'jobs.retry': ({ jid }) => {
      const job = state.jobs.find((j) => j.jid === jid);
      if (!job) reject(404, 'not_found');
      if (job.phase !== 'FAILED') reject(409, 'job_in_progress');
      const from = job.failed_stage === 'SUMMARIZING' ? 'SUMMARIZING' : 'TRANSCRIBING';
      Object.assign(job, { phase: 'PENDING', attempt: job.attempt + 1, revision: job.revision + 1, error_code: null, retry_at_utc: null, failed_stage: null });
      const note = state.notes.find((n) => n.sid === job.sid);
      if (note) note.status = 'processing';
      commit();
      runJob(job, from);
      return { ...job };
    },
    'errors.dismiss': ({ code }) => {
      if (!READ_AWAY_ERRORS.includes(code)) reject(409, 'invalid_state');
      const had = state.errors.some((e) => e.code === code);
      state.errors = state.errors.filter((e) => e.code !== code);
      const told = code === 'crash_recovered' && state.notice?.code === 'recovered_from_crash';
      if (told) state.notice = null;
      if (had || told) commit();
      return { ok: true };
    },

    'history.list': () => {
      syncSessionRecord();
      return state.sessions.map(({ intervals: _i, events: _e, clip: _c, job: _j, ...item }) => ({ ...item }));
    },
    'history.get': ({ sid }) => {
      syncSessionRecord();
      const d = sessionDetail(sid);
      if (!d) reject(404, 'not_found');
      return { ...d, intervals: d.intervals.map((i) => ({ ...i })), events: d.events.map((e) => ({ ...e, alerts: [...e.alerts] })) };
    },

    'data.delete': (scope) => {
      if (scope.scope === 'note') {
        // The recording, transcript and note go; the session's history record stays.
        state.notes = state.notes.filter((n) => n.sid !== scope.sid);
        state.jobs = state.jobs.filter((j) => j.sid !== scope.sid);
        const d = sessionDetail(scope.sid);
        if (d) {
          d.has_note = false;
          d.clip = null;
          d.job = null;
        }
      } else if (scope.scope === 'session') {
        state.sessions = state.sessions.filter((s) => s.sid !== scope.sid);
        state.notes = state.notes.filter((n) => n.sid !== scope.sid);
        state.jobs = state.jobs.filter((j) => j.sid !== scope.sid);
      } else {
        state.sessions = [];
        state.notes = [];
        state.jobs = [];
        state.storage.used_bytes = 0;
      }
      commit();
      return { accepted: true, pending_files: 0 };
    },

    'window.show_main': (payload) => {
      if (payload && payload.route) emit('navigate', { route: payload.route });
      return { ok: true };
    },
    'window.show_check': () => ({ ok: true }),
    'window.check_pin': () => ({ ok: true }),
    'app.quit': () => ({ ok: true }),

    'dev.status': () => devGuard(),
    'dev.configure': (patch) => {
      devGuard();
      state.dev = { ...state.dev, ...patch };
      if (!state.dev.sim_camera) state.dev.scenario = 'awake';
      return { ...state.dev };
    },
    'dev.scenario': ({ scenario }) => {
      devGuard();
      setScenario(scenario);
      return { ...state.dev };
    },
  };

  function devGuard(): DevStatus {
    if (state.build !== 'dev') reject(404, 'not_available');
    return { ...state.dev };
  }

  function setScenario(scenario: DevScenario): void {
    state.dev.scenario = scenario;
    clearAll(scenarioTimers);
    if (!state.session || state.session.openedAt === null) return;
    const t = (ms: number, fn: () => void) => scenarioTimers.push(after(ms, fn));
    if (scenario === 'eyes_closed') {
      if (state.event) return;
      t(800, () => {
        state.detection = { level: 'suspect', face: 'ok', hold: null };
        commit();
      });
      // The signs of sleep are confirmed when they have gone on for a minute (DEC-054).
      t(60_000, () => confirmDrowsiness('eye_closure'));
    } else if (scenario === 'nod_pattern') {
      // Nodding off and jerking awake: the eyes open every time, so nothing is confirmed.
      state.detection = { level: 'normal', face: 'ok', hold: null };
      commit();
    } else if (scenario === 'looking_down') {
      state.detection = { level: 'normal', face: 'ok', hold: 'looking_down' };
      commit();
    } else if (scenario === 'face_lost') {
      t(2000, () => {
        state.detection = { level: 'normal', face: 'unrecognized', hold: null };
        commit();
      });
      t(15_000, () => {
        state.detection = { level: 'normal', face: 'away', hold: null };
        commit();
      });
    } else {
      state.detection = { level: 'normal', face: 'ok', hold: null };
      commit();
      // Valid open eyes facing front for 3 s count as an (estimated) awake confirmation.
      if (scenario === 'awake' && state.event) t(3000, () => closeEvent('estimated'));
    }
  }

  function secretsView() {
    return {
      masked: {
        pushover_user_key: mask(state.secrets.pushover_user_key),
        pushover_app_token: mask(state.secrets.pushover_app_token),
        openai_api_key: mask(state.secrets.openai_api_key),
      },
    };
  }

  function refreshConfigured(): void {
    const push = Boolean(state.secrets.pushover_user_key && state.secrets.pushover_app_token);
    const openai = Boolean(state.secrets.openai_api_key);
    if (push !== state.setup.pushover_configured || openai !== state.setup.openai_configured) {
      state.setup.pushover_configured = push;
      state.setup.openai_configured = openai;
      if (!push) state.setup.mobile_check = 'untested';
      commit();
    }
  }

  function toListItem(n: MockNote): NoteListItem {
    return {
      sid: n.sid,
      title: n.title,
      started_utc: n.started_utc,
      ended_utc: n.ended_utc,
      duration_ms: n.duration_ms,
      status: n.status,
      variant: n.variant,
      seen: n.seen,
      dozed_count: n.dozed.length,
      job: n.job ? { ...n.job } : null,
    };
  }

  // Scene presets (screenshots, manual review).
  applyScene(opts.scene, state, {
    perf,
    startJobTimers: () => undefined,
    resumeEscalation: (alreadyMs) => scheduleEscalation(alreadyMs),
    setDevicesForSession,
  });
  refreshConfiguredSilently();

  function refreshConfiguredSilently(): void {
    state.setup.pushover_configured = Boolean(state.secrets.pushover_user_key && state.secrets.pushover_app_token);
    state.setup.openai_configured = Boolean(state.secrets.openai_api_key);
  }

  // Heartbeat: resync counters every 2 s while something is running.
  window.setInterval(() => {
    if (state.backendDown) return;
    if (state.session || state.event) commit();
  }, 2000);

  if (state.backendDown) {
    window.setTimeout(() => emit('backend', { alive: false }), 300);
  }

  const invoke = (async (name: CommandName, payload?: unknown) => {
    await new Promise((r) => window.setTimeout(r, 60));
    if (state.backendDown && name !== 'state.get') reject(503, 'backend_down');
    const handler = handlers[name] as ((p: unknown) => unknown) | undefined;
    if (!handler) reject(0, 'bad_request', `unknown command ${String(name)}`);
    return handler(payload);
  }) as Bridge['invoke'];

  return {
    role: opts.role,
    invoke,
    on(event, listener) {
      const set = listeners[event] as Set<typeof listener>;
      set.add(listener);
      return () => set.delete(listener);
    },
  };
}
