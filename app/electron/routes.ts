/**
 * Command → local API mapping. The renderer can only name a command from the closed set
 * in the contract; it can never supply a URL, a path or a command string (SPEC 9.2 경계).
 * Identifiers are validated before they are placed in a path.
 */
import { COMMAND_NAMES, type CommandName } from '../src/shared/contract';

export interface ApiCall {
  method: 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE';
  path: string;
  body?: unknown;
}

export class BridgeFailure extends Error {
  constructor(
    public status: number,
    public code: string,
    message?: string,
  ) {
    super(message ?? code);
  }
}

const ID = /^[A-Za-z0-9_-]{1,80}$/;
const SECRET = /^(pushover_user_key|pushover_app_token|openai_api_key)$/;

function id(value: unknown): string {
  if (typeof value !== 'string' || !ID.test(value)) throw new BridgeFailure(422, 'bad_request', 'invalid identifier');
  return value;
}

function obj(value: unknown): Record<string, unknown> {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) throw new BridgeFailure(422, 'bad_request');
  return value as Record<string, unknown>;
}

function pick(source: Record<string, unknown>, keys: string[]): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const key of keys) if (source[key] !== undefined) out[key] = source[key];
  return out;
}

/** Commands answered by the main process itself, never forwarded. */
export const LOCAL_COMMANDS = new Set<CommandName>(['window.show_main', 'window.show_check', 'window.check_pin', 'app.quit']);

export function isCommand(name: unknown): name is CommandName {
  return typeof name === 'string' && (COMMAND_NAMES as readonly string[]).includes(name);
}

export function toApiCall(name: CommandName, payload: unknown): ApiCall {
  switch (name) {
    case 'state.get':
      return { method: 'GET', path: '/state' };
    case 'onboarding.complete':
      return { method: 'POST', path: '/onboarding/complete' };
    case 'session.start':
      return { method: 'POST', path: '/sessions', body: pick(obj(payload), ['recording', 'external_summary']) };
    case 'session.action':
      return { method: 'POST', path: '/sessions/current/actions', body: pick(obj(payload), ['action']) };
    case 'consent.update':
      return { method: 'POST', path: '/sessions/current/consent', body: pick(obj(payload), ['recording', 'external_summary']) };
    case 'event.ack': {
      const p = obj(payload);
      return { method: 'POST', path: `/events/${id(p.eid)}/ack`, body: pick(p, ['reason', 'command_id']) };
    }
    case 'calibration.prepare':
      return { method: 'POST', path: '/calibration/prepare' };
    case 'calibration.start':
      return { method: 'POST', path: '/calibration/start' };
    case 'calibration.cancel':
      return { method: 'POST', path: '/calibration/cancel' };
    case 'check.start':
      return { method: 'POST', path: '/check/start' };
    case 'check.stop':
      return { method: 'POST', path: '/check/stop' };
    case 'devices.list':
      return { method: 'GET', path: '/devices' };
    case 'devices.probe_camera':
      return { method: 'POST', path: '/devices/probe/camera', body: pick(obj(payload ?? {}), ['id']) };
    case 'devices.probe_mic':
      return { method: 'POST', path: '/devices/probe/mic', body: pick(obj(payload ?? {}), ['id']) };
    case 'mobile.test':
      return { method: 'POST', path: '/mobile/test' };
    case 'mobile.observe':
      return {
        method: 'POST',
        path: '/mobile/observations',
        body: pick(obj(payload), ['test_id', 'eid', 'displayed_on', 'vibration', 'device_model', 'iphone_locked', 'watch_worn', 'focus_mode', 'memo']),
      };
    case 'settings.get':
      return { method: 'GET', path: '/settings' };
    case 'settings.update':
      return {
        method: 'PATCH',
        path: '/settings',
        body: pick(obj(payload), ['sensitivity', 'retention_days', 'prevent_sleep', 'camera_id', 'mic_id', 'summary_model', 'monthly_budget_usd', 'lcd_flip', 'lcd_design']),
      };
    case 'secrets.get':
      return { method: 'GET', path: '/secrets' };
    case 'secrets.set': {
      const p = obj(payload);
      if (typeof p.name !== 'string' || !SECRET.test(p.name)) throw new BridgeFailure(422, 'bad_request');
      return { method: 'PUT', path: `/secrets/${p.name}`, body: pick(p, ['value']) };
    }
    case 'secrets.clear': {
      const p = obj(payload);
      if (typeof p.name !== 'string' || !SECRET.test(p.name)) throw new BridgeFailure(422, 'bad_request');
      return { method: 'DELETE', path: `/secrets/${p.name}` };
    }
    case 'notes.list':
      return { method: 'GET', path: '/notes' };
    case 'notes.get':
      return { method: 'GET', path: `/notes/${id(obj(payload).sid)}` };
    case 'notes.mark_seen':
      return { method: 'POST', path: `/notes/${id(obj(payload).sid)}/seen` };
    case 'jobs.retry':
      return { method: 'POST', path: `/jobs/${id(obj(payload).jid)}/retry` };
    case 'errors.dismiss':
      return { method: 'POST', path: `/errors/${id(obj(payload).code)}/dismiss` };
    case 'history.list':
      return { method: 'GET', path: '/sessions' };
    case 'history.get':
      return { method: 'GET', path: `/sessions/${id(obj(payload).sid)}` };
    case 'data.delete': {
      const p = obj(payload);
      if (p.scope === 'note') return { method: 'DELETE', path: `/notes/${id(p.sid)}` };
      if (p.scope === 'session') return { method: 'DELETE', path: `/sessions/${id(p.sid)}` };
      if (p.scope === 'all') return { method: 'DELETE', path: '/data' };
      throw new BridgeFailure(422, 'bad_request');
    }
    case 'dev.status':
      return { method: 'GET', path: '/dev/status' };
    case 'dev.configure':
      return { method: 'POST', path: '/dev/configure', body: pick(obj(payload), ['sim_camera', 'sim_mic', 'api_stub', 'stt']) };
    case 'dev.scenario':
      return { method: 'POST', path: '/dev/scenario', body: pick(obj(payload), ['scenario']) };
    default:
      throw new BridgeFailure(422, 'bad_request');
  }
}

/** Tray label helpers — colour is never the only signal: every state also has text (PRD 6). */
export type TrayState = 'idle' | 'monitoring' | 'alerting' | 'paused' | 'error';

export interface TrayModel {
  state: TrayState;
  status: string;
  camera: string;
  mic: string;
  canPause: boolean;
  canResume: boolean;
  canStop: boolean;
  unseen: number;
}

interface SnapshotLike {
  phase: string;
  session: { pause_reason: string | null } | null;
  devices: { camera: { state: string; reason: string | null }; mic: { state: string; reason: string | null } };
  unseen_notes: number;
}

export function trayModel(snapshot: SnapshotLike | null, backendAlive: boolean): TrayModel {
  if (!backendAlive || snapshot === null) {
    // Never claim "collecting" when the backend is not answering (FR-06).
    return {
      state: 'error',
      status: '오류 · 백엔드 응답 없음 (수집 상태 확인 불가)',
      camera: '카메라: 확인할 수 없음',
      mic: '마이크: 확인할 수 없음',
      canPause: false,
      canResume: false,
      canStop: false,
      unseen: 0,
    };
  }
  const cam = snapshot.devices.camera;
  const mic = snapshot.devices.mic;
  const camera = cam.state === 'on' ? '카메라: 사용 중' : cam.state === 'error' ? '카메라: 오류 (연결 확인 필요)' : '카메라: 꺼짐';
  const micText =
    mic.state === 'on'
      ? '마이크: 사용 중 (최근 음성만 메모리에 유지)'
      : mic.state === 'error'
        ? '마이크: 오류 (감지는 계속됨)'
        : mic.reason === 'no_consent'
          ? '마이크: 꺼짐 (녹음 허가 없음)'
          : mic.reason === 'storage_blocked'
            ? '마이크: 꺼짐 (저장 공간 부족)'
            : '마이크: 꺼짐';
  let state: TrayState = 'idle';
  let status = '대기 · 학습 세션 없음';
  switch (snapshot.phase) {
    case 'MONITORING':
      state = 'monitoring';
      status = '감지 중';
      break;
    case 'ALERTING':
      state = 'alerting';
      status = '각성 지원 중 · 확인 필요';
      break;
    case 'PAUSED':
      state = 'paused';
      status =
        snapshot.session?.pause_reason === 'sleep'
          ? '일시정지 · 절전 복귀 후 재개를 기다림'
          : snapshot.session?.pause_reason === 'no_response'
            ? '일시정지 · 반응 없음 (휴식 권장)'
            : '일시정지';
      break;
    case 'DEVICE_ERROR':
      state = 'error';
      status = '오류 · 카메라 연결 끊김 (수집 중단)';
      break;
    case 'CALIBRATING':
      state = 'monitoring';
      status = '개인 기준 보정 중';
      break;
    case 'CHECKING':
      state = 'monitoring';
      status = '감지 확인 중 · 알림과 기록 없음';
      break;
  }
  return {
    state,
    status,
    camera,
    mic: micText,
    canPause: snapshot.phase === 'MONITORING' || snapshot.phase === 'ALERTING',
    canResume: snapshot.phase === 'PAUSED' || snapshot.phase === 'DEVICE_ERROR',
    canStop: snapshot.session !== null,
    unseen: snapshot.unseen_notes,
  };
}
