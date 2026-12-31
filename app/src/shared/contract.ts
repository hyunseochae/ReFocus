/**
 * ReFocus — renderer ↔ main ↔ backend contract (single source of truth).
 *
 * Boundary (SPEC 9.2): UI → restricted preload IPC → Electron main → FastAPI (127.0.0.1).
 * The renderer never sees a URL, port, token or file path. It can only call the closed
 * set of commands in `Commands` and listen to the events in `BridgeEvents`.
 * JSON field names are snake_case end to end (same as the backend).
 * All `*_utc` fields are ISO-8601 strings for display only; range math uses monotonic ms.
 */

export const CONTRACT_VERSION = 1;

export type Build = 'dev' | 'release';

/**
 * App-level phase. `STOPPED` is a stored session status, not a live phase.
 * `CHECKING` = the detection check window runs a dry run: camera on, no session, nothing recorded or sent.
 */
export type Phase = 'IDLE' | 'CALIBRATING' | 'CHECKING' | 'MONITORING' | 'ALERTING' | 'PAUSED' | 'DEVICE_ERROR';

/** Lecture recording permission, asked per session (FR-32). Anything but `permitted` = detection only. */
export type RecordingPermission = 'permitted' | 'denied' | 'unknown';

export type Sensitivity = 'low' | 'standard' | 'high';
export type RetentionDays = 1 | 7 | 30;

export interface DeviceStatus {
  /** Actual handle state, not the desired one. */
  state: 'off' | 'on' | 'error';
  name: string | null;
  /** Why it is off / in error. */
  reason: null | 'no_consent' | 'paused' | 'disconnected' | 'busy' | 'no_device' | 'read_failed' | 'storage_blocked' | 'write_failed';
}

export interface SessionView {
  sid: string;
  started_utc: string;
  /** Sum of active intervals at snapshot time (pauses excluded). */
  active_ms: number;
  /** True while an active interval is open; the UI may interpolate locally between snapshots. */
  ticking: boolean;
  recording: RecordingPermission;
  external_summary: boolean;
  pause_reason: null | 'user' | 'sleep' | 'no_response' | 'device' | 'consent';
  event_count: number;
  /**
   * How much of this session is recorded on disk so far (DEC-048: the whole session, one
   * file; a pause adds nothing). Null when nothing is being recorded: no permission, the
   * permission was withdrawn, storage is blocked, or a write failed.
   */
  recorded_ms: number | null;
}

export interface DetectionView {
  /** `suspect` = continuous closure ≥ 0.8 s. Confirmation moves the phase to ALERTING. */
  level: 'normal' | 'suspect';
  /** `unrecognized` after 2 s without a valid face, `away` ("자리 비움 가능") after 15 s. */
  face: 'ok' | 'unrecognized' | 'away';
  /**
   * Why closed-looking lids are currently NOT counted (judgement held, not drowsiness):
   * typing = keyboard / mouse in use; looking_down = head lowered, eyes hidden from the camera
   * (a long uninterrupted stretch still alerts); turned = face turned far to the side.
   */
  hold: null | 'typing' | 'looking_down' | 'turned';
}

/**
 * What most of the confirmed minute looked like (DEC-054): eye_closure = the eyes were seen closed;
 * head_down = the head was lowered with the eyes hidden. nod_pattern = repeated closures + head drop,
 * found only in events recorded before 2026-12-30 — it is no longer produced.
 */
export type DrowsinessReason = 'eye_closure' | 'nod_pattern' | 'head_down';

export type AlertStage = 'mobile_1' | 'mobile_2' | 'pc';
export type AlertStageStatus = 'scheduled' | 'held' | 'requested' | 'request_failed' | 'shown' | 'skipped' | 'cancelled';

export interface OpenEventView {
  eid: string;
  detected_utc: string;
  /** Monotonic ms since confirmation, at snapshot time. */
  elapsed_ms: number;
  reason: DrowsinessReason;
  stages: Record<AlertStage, AlertStageStatus>;
  /** True from +20 s (with drowsiness evidence) until the event closes. Drives the S09 overlay. */
  pc_alert: boolean;
}

export type JobPhase = 'PENDING' | 'TRANSCRIBING' | 'SUMMARIZING' | 'COMPLETED' | 'FAILED' | 'CANCELLED';
export type NoteVariant = 'full' | 'transcript_only' | 'no_speech';

/** One per recorded session: transcribe the whole recording once, then summarise it once (DEC-048). */
export interface JobView {
  jid: string;
  sid: string;
  phase: JobPhase;
  /** Stage to resume from when `phase === 'FAILED'`. */
  failed_stage: null | 'PENDING' | 'TRANSCRIBING' | 'SUMMARIZING';
  attempt: number;
  revision: number;
  /**
   * null | 'queue_overflow' | 'stt_model_missing' | 'stt_failed' | 'summary_auth' | 'summary_rate_limited'
   * | 'summary_server' | 'summary_format' | 'summary_evidence' | 'summary_response_lost' | 'summary_budget'
   * | 'summary_network' | 'clip_missing' | 'clip_corrupt' | 'interrupted'
   */
  error_code: string | null;
  /** Automatic retry scheduled at this time (429/5xx), else null. */
  retry_at_utc: string | null;
  variant: NoteVariant | null;
  updated_utc: string;
}

export interface CalibrationView {
  has_baseline: boolean;
  device_name: string | null;
  calibrated_utc: string | null;
  running: boolean;
  /** position = camera on, preview only; open_eyes = 0–15 s; blink = 15–20 s. */
  step: null | 'position' | 'open_eyes' | 'blink';
  elapsed_ms: number;
  /** Running valid-frame ratio during measurement (0..1). */
  valid_ratio: number | null;
  last_result: null | { ok: boolean; valid_ratio: number; reason: null | 'low_valid' | 'camera_error' | 'cancelled' };
}

export type MobileCheck =
  | 'untested'
  | 'request_ok' // API accepted the request — proves nothing about the device (FR-17)
  | 'request_failed'
  | 'observed_ok' // a human recorded display + vibration
  | 'observed_no_vibration'
  | 'observed_not_received';

export interface SetupView {
  onboarded: boolean;
  pushover_configured: boolean;
  openai_configured: boolean;
  mobile_check: MobileCheck;
  stt_model: 'ready' | 'missing' | 'downloading' | 'error';
}

export interface StorageView {
  used_bytes: number;
  quota_bytes: number;
  free_bytes: number;
  /** True when new audio cannot be preserved (free < 500 MB or user data ≥ 2 GB). Detection continues. */
  blocked: boolean;
  reason: null | 'low_disk' | 'quota';
}

export type AppErrorCode =
  | 'backend_down'
  | 'camera_disconnected'
  | 'camera_busy'
  | 'mic_disconnected'
  | 'push_request_failed'
  | 'push_auth'
  | 'push_not_configured'
  | 'summary_auth'
  | 'summary_failed'
  | 'summary_budget'
  | 'stt_model_missing'
  | 'storage_blocked'
  | 'clip_write_failed'
  | 'crash_recovered';

export interface AppError {
  code: AppErrorCode;
  since_utc: string;
  /** Short machine detail (never contains keys, transcripts or lecture names). */
  detail: string | null;
}

/**
 * Entries that only report something already over, with nothing left to put right. Reading one on
 * the 오류·연결 screen acknowledges it ('errors.dismiss') and it leaves the list (DEC-057). The
 * backend holds the same set and refuses every other code: a problem that still stands is not
 * read away, it goes when the problem goes.
 */
export const READ_AWAY_ERRORS: readonly AppErrorCode[] = ['crash_recovered'];

export interface Notice {
  /** rest = +60 s no response (FR-21); sleep = paused by system sleep, waiting for manual resume (FR-07). */
  code: 'rest_recommended' | 'paused_by_sleep' | 'recovered_from_crash' | 'queue_overflow';
  since_utc: string;
}

export interface Snapshot {
  version: typeof CONTRACT_VERSION;
  /** Strictly increasing. On a gap or reconnect the main process re-reads GET /state. */
  seq: number;
  build: Build;
  phase: Phase;
  session: SessionView | null;
  devices: { camera: DeviceStatus; mic: DeviceStatus };
  detection: DetectionView;
  event: OpenEventView | null;
  /** Non-terminal jobs plus FAILED ones that still await a manual retry. */
  jobs: JobView[];
  calibration: CalibrationView;
  setup: SetupView;
  storage: StorageView;
  unseen_notes: number;
  notice: Notice | null;
  errors: AppError[];
}

/**
 * The eyes the expression LCD can draw (DEC-050). The same names, in the same order, as the
 * backend's `config.LCD_DESIGNS`.
 */
export type LcdDesign = 'round' | 'pupil' | 'pixel' | 'cat' | 'ring';

export interface Settings {
  sensitivity: Sensitivity;
  retention_days: RetentionDays;
  /** Default OFF (FR-07). */
  prevent_sleep: boolean;
  camera_id: string | null;
  mic_id: string | null;
  summary_model: string;
  monthly_budget_usd: number;
  /**
   * Expression LCD (optional hardware, DEC-046) drawn turned 180°. Default OFF = the eyes
   * read correctly with the board's USB connector on the left. Stored even when no display
   * is connected; applied the next time one is.
   */
  lcd_flip: boolean;
  /**
   * Which eyes the expression LCD draws (DEC-050). Default 'round'. Stored even when no
   * display is connected; a display with older firmware keeps its one design.
   */
  lcd_design: LcdDesign;
}

export type SecretName = 'pushover_user_key' | 'pushover_app_token' | 'openai_api_key';

export interface SecretsView {
  /** Masked for display, e.g. "••••••••3fK2". Null when not set. Raw values never reach the renderer. */
  masked: Record<SecretName, string | null>;
}

export interface DeviceInfo {
  id: string;
  name: string;
  is_default: boolean;
}

export interface CameraProbe {
  ok: boolean;
  name: string | null;
  /** Open and read are checked separately (FR-08). */
  opened: boolean;
  first_frame: boolean;
  width: number | null;
  height: number | null;
  fps: number | null;
  error: null | 'no_device' | 'busy' | 'read_failed';
}

export interface MicProbe {
  ok: boolean;
  name: string | null;
  native_rate: number | null;
  /** Peak level over the probe window in dBFS (≤ 0). Nothing is recorded. */
  peak_dbfs: number | null;
  error: null | 'no_device' | 'busy' | 'format';
}

export interface MobileTestResult {
  test_id: string;
  sent_utc: string;
  request_ok: boolean;
  /** HTTP status or 'network' | 'not_configured' | 'timeout'. */
  provider_status: string;
  request_id: string | null;
}

/** A human observation of a real device. Kept apart from API results (FR-17). */
export interface MobileObservation {
  /** Exactly one of test_id (test button) / eid (real detection path). */
  test_id?: string;
  eid?: string;
  displayed_on: 'watch' | 'iphone' | 'both' | 'none';
  vibration: boolean;
  device_model: string;
  iphone_locked: boolean;
  watch_worn: boolean | null;
  focus_mode: boolean;
  memo?: string;
}

export interface Segment {
  seg_id: string;
  /** Position in the recording, ms from its first sample. */
  t0: number;
  t1: number;
  text: string;
  flag: 'ok' | 'uncertain';
  /** Spoken, at least in part, while the user dozed (inside one of `NoteDetail.dozed`). */
  dozed: boolean;
}

/**
 * A stretch of the recording the user dozed through: from the start of the sign that was
 * confirmed (e.g. 2 s before an eye-closure confirmation) to the end of the event. Worked
 * out on this PC from the session's events; never sent anywhere. "False alarm" answers and
 * events that fell into unrecorded time (a pause, a lost microphone) are not listed.
 */
export interface DozedRange {
  eid: string;
  /** Position in the recording, ms from its first sample. */
  t0: number;
  t1: number;
  detected_utc: string;
  closed_utc: string | null;
  reason: DrowsinessReason;
  reaction: null | 'direct' | 'estimated' | 'interrupted';
}

export interface Cited {
  /** Optional short label (concept / term name). */
  label?: string;
  text: string;
  /** seg_ids that back this sentence. Never empty for displayed items. */
  evidence: string[];
}

export interface NoteBody {
  topic: Cited;
  summary: Cited[];
  concepts: Cited[];
  terms: Cited[];
  principles: Cited[];
  examples: Cited[];
  prerequisites: Cited[];
}

/** The recording of one whole session. */
export interface ClipView {
  cid: string;
  duration_ms: number;
  /** Wall-clock of the first sample (display only). */
  start_utc: string;
  /** Real-time holes (a pause, mic loss, overrun). Never filled with silence or guessed text. */
  gaps: { at_ms: number; duration_ms: number }[];
  /** True when the backend stopped uncleanly and the recording was sealed from what had reached the disk. */
  partial: boolean;
  /** Opaque media URL (custom protocol) usable as <audio src>. */
  audio_url: string;
}

export type NoteStatus = 'processing' | 'ready' | 'failed' | 'partial';

/** The note of one recorded session (DEC-048). It exists once the session has stopped and its recording is sealed. */
export interface NoteListItem {
  sid: string;
  title: string;
  started_utc: string;
  ended_utc: string | null;
  /** Length of the recording. */
  duration_ms: number;
  status: NoteStatus;
  variant: NoteVariant | null;
  seen: boolean;
  /** How many dozed ranges are marked in this note. */
  dozed_count: number;
  job: JobView | null;
}

export interface NoteDetail extends NoteListItem {
  model: string | null;
  clip: ClipView | null;
  /** Where the user dozed, in recording order. */
  dozed: DozedRange[];
  /** The transcript of the whole recording. */
  segments: Segment[];
  /** Null when there is no summary (no external consent, no speech, failure). */
  note: NoteBody | null;
  /** Summary items dropped because their evidence could not be verified. */
  hidden_count: number;
}

export interface AlertRecord {
  stage: AlertStage;
  attempted_utc: string | null;
  provider_status: string;
}

export interface EventRecord {
  eid: string;
  detected_utc: string;
  closed_utc: string | null;
  reason: DrowsinessReason;
  /** null = no confirmed reaction (+60 s). */
  reaction: null | 'direct' | 'estimated' | 'false_alarm' | 'interrupted';
  /** Detection → awake confirmation. NULL when unconfirmed — never shown as 0. */
  awake_ms: number | null;
  alerts: AlertRecord[];
  /** Marked after a crash: the event was open when the backend stopped. */
  incomplete: boolean;
  observations: number;
}

export interface SessionListItem {
  sid: string;
  started_utc: string;
  ended_utc: string | null;
  status: 'active' | 'stopped' | 'interrupted';
  active_ms: number;
  event_count: number;
  recording: RecordingPermission;
  /** The session has a sealed recording, so there is a note to open (it may still be in the making). */
  has_note: boolean;
}

export interface SessionDetail extends SessionListItem {
  /** The session's recording, when it has one. */
  clip: null | { cid: string; duration_ms: number; partial: boolean };
  job: JobView | null;
  intervals: { begin_utc: string; end_utc: string | null; duration_ms: number }[];
  events: EventRecord[];
}

/**
 * Low-rate preview for the calibration screen (S03) and the detection check window.
 * Landmark points, plus a small copy of the camera frame for display (DEC-008). The image is
 * sent only while one of those screens is open; it is never stored, logged or sent off the PC.
 */
export interface PreviewFrame {
  valid: boolean;
  reason: null | 'no_face' | 'multi_face' | 'low_confidence' | 'occluded' | 'frame_gap';
  /** Flat [x0,y0,x1,y1,…] normalized 0..1, already mirrored for a selfie view. Empty when no face. */
  points: number[];
  /** Index ranges into `points` (pairs) for the eye contours, so the UI can accent them. */
  eyes: [number, number][];
  /** EAR ratio vs. baseline (null before a baseline exists → raw EAR in `ear`). */
  r: number | null;
  ear: number | null;
  pitch_deg: number | null;
  /** Raw head yaw (left / right). Absent in older payloads. */
  yaw_deg?: number | null;
  /** Mirrored JPEG data URL of the frame the points belong to. Display only — do not keep it. */
  image?: string | null;
  /** Present only on frames sent for the detection check window. */
  check?: CheckFrame | null;
}

/**
 * What the detector made of one frame — shown in the detection check window (DEC-043).
 * `dry_run`: outside a session; nothing is recorded or sent. `session`: the real session's detector.
 */
export interface CheckFrame {
  mode: 'dry_run' | 'session';
  level: DetectionView['level'];
  face: DetectionView['face'];
  hold: DetectionView['hold'];
  /** How long the closure being counted has lasted. Shown as suspected from `limits.suspect_ms`; confirms nothing by itself. */
  closed_ms: number;
  /**
   * Observed time that has looked like sleep — eyes not seen open (closed, or hidden by a lowered head),
   * hands off the PC, head not turning. Confirms at `limits.confirm_ms` (DEC-054). 0 when nothing is counted.
   */
  asleep_ms: number;
  /** Confirmations since the window started watching. The stream is throttled, so this is a counter, not a flag. */
  confirmations: number;
  last_reason: DrowsinessReason | null;
  /** Head pitch below the recent open-eye pose (positive = lowered). */
  pitch_down_deg: number | null;
  /** Time since the last keyboard / mouse input. Elapsed time only. Null = unknown. */
  input_idle_ms: number | null;
  /** Session only: no new confirmation for this long after an event ended (FR-14). */
  cooldown_ms: number;
  event_open: boolean;
  sensitivity: Sensitivity;
  limits: {
    close_r: number;
    open_r: number;
    suspect_ms: number;
    /** How long the signs of sleep must add up to (`asleep_ms`). One minute. */
    confirm_ms: number;
    head_low_deg: number;
    turned_yaw_deg: number;
    input_active_ms: number;
  };
}

/** FR-36: dev build only. In a release build every dev.* command rejects with `not_available`. */
export interface DevStatus {
  enabled: boolean;
  sim_camera: boolean;
  sim_mic: boolean;
  api_stub: boolean;
  scenario: DevScenario;
}
export type DevScenario = 'awake' | 'eyes_closed' | 'face_lost' | 'nod_pattern' | 'writing' | 'looking_down';

/**
 * `note`: the session's recording, transcript and note go; its history record stays.
 * `session`: the session and everything of it. `all`: every session.
 */
export type DeleteScope = { scope: 'note'; sid: string } | { scope: 'session'; sid: string } | { scope: 'all' };

/** Closed command set. `[payload, result]`. */
export interface Commands {
  'state.get': [void, Snapshot];
  'onboarding.complete': [void, Snapshot];

  'session.start': [{ recording: RecordingPermission; external_summary: boolean }, Snapshot];
  'session.action': [{ action: 'pause' | 'resume' | 'stop' }, Snapshot];
  /** Change consent of the active session. Revoking recording applies immediately (S14). */
  'consent.update': [{ recording?: RecordingPermission; external_summary?: boolean }, Snapshot];
  /** `stop` = close the alert and pause the session. `command_id` makes the call idempotent. */
  'event.ack': [{ eid: string; reason: 'awake' | 'false_alarm' | 'stop'; command_id: string }, Snapshot];

  'calibration.prepare': [void, Snapshot];
  'calibration.start': [void, Snapshot];
  'calibration.cancel': [void, Snapshot];

  /** Detection check: with no session a dry run (camera only, nothing recorded); during a session it only watches. */
  'check.start': [void, Snapshot];
  /** Stops the stream. Ends a dry run and releases the camera; never touches a session. */
  'check.stop': [void, Snapshot];

  'devices.list': [void, { cameras: DeviceInfo[]; mics: DeviceInfo[] }];
  'devices.probe_camera': [{ id: string | null }, CameraProbe];
  'devices.probe_mic': [{ id: string | null }, MicProbe];

  'mobile.test': [void, MobileTestResult];
  'mobile.observe': [MobileObservation, { ok: true }];

  'settings.get': [void, Settings];
  'settings.update': [Partial<Settings>, Settings];
  'secrets.get': [void, SecretsView];
  'secrets.set': [{ name: SecretName; value: string }, SecretsView];
  'secrets.clear': [{ name: SecretName }, SecretsView];

  'notes.list': [void, NoteListItem[]];
  'notes.get': [{ sid: string }, NoteDetail];
  'notes.mark_seen': [{ sid: string }, { ok: true }];
  'jobs.retry': [{ jid: string }, JobView];
  /** The user has read this entry. Only a code in READ_AWAY_ERRORS is accepted (409 otherwise). */
  'errors.dismiss': [{ code: AppErrorCode }, { ok: true }];

  'history.list': [void, SessionListItem[]];
  'history.get': [{ sid: string }, SessionDetail];

  'data.delete': [DeleteScope, { accepted: true; pending_files: number }];

  'window.show_main': [{ route?: string } | void, { ok: true }];
  /** Opens (or focuses) the separate detection check window. */
  'window.show_check': [void, { ok: true }];
  /** Keeps the detection check window above other apps, or not. */
  'window.check_pin': [{ on: boolean }, { ok: true }];
  'app.quit': [void, { ok: true }];

  'dev.status': [void, DevStatus];
  'dev.configure': [{ sim_camera?: boolean; sim_mic?: boolean; api_stub?: boolean }, DevStatus];
  'dev.scenario': [{ scenario: DevScenario }, DevStatus];
}

export type CommandName = keyof Commands;
export const COMMAND_NAMES: readonly CommandName[] = [
  'state.get',
  'onboarding.complete',
  'session.start',
  'session.action',
  'consent.update',
  'event.ack',
  'calibration.prepare',
  'calibration.start',
  'calibration.cancel',
  'check.start',
  'check.stop',
  'devices.list',
  'devices.probe_camera',
  'devices.probe_mic',
  'mobile.test',
  'mobile.observe',
  'settings.get',
  'settings.update',
  'secrets.get',
  'secrets.set',
  'secrets.clear',
  'notes.list',
  'notes.get',
  'notes.mark_seen',
  'jobs.retry',
  'errors.dismiss',
  'history.list',
  'history.get',
  'data.delete',
  'window.show_main',
  'window.show_check',
  'window.check_pin',
  'app.quit',
  'dev.status',
  'dev.configure',
  'dev.scenario',
];

/** Rejections carry a stable code; the UI maps codes to Korean copy. */
export interface BridgeError {
  /** HTTP-ish status: 401, 404, 409, 410, 422, 503 (backend down), 0 (bridge). */
  status: number;
  /**
   * e.g. 'calibration_required' | 'camera_unavailable' | 'session_exists' | 'invalid_state' | 'not_found'
   * | 'deletion_scheduled' | 'job_in_progress' | 'not_configured' | 'not_available' | 'backend_down' | 'bad_request'
   */
  code: string;
  message?: string;
}

export interface BridgeEvents {
  snapshot: Snapshot;
  preview: PreviewFrame;
  /** Emitted by main when 3 consecutive 2-second heartbeats are missed, and again on recovery. */
  backend: { alive: boolean };
  /** Main asks the renderer to navigate (tray "열기", note badge click). */
  navigate: { route: string };
}

/** What preload exposes as `window.refocus`. */
export interface Bridge {
  invoke<K extends CommandName>(name: K, ...payload: Commands[K][0] extends void ? [] : [Commands[K][0]]): Promise<Commands[K][1]>;
  on<E extends keyof BridgeEvents>(event: E, listener: (payload: BridgeEvents[E]) => void): () => void;
  /** 'main' = dashboard window, 'overlay' = S09 full-screen alert window, 'check' = detection check window. */
  readonly role: 'main' | 'overlay' | 'check';
}

declare global {
  interface Window {
    refocus: Bridge;
  }
}
