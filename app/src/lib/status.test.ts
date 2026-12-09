import { describe, expect, it } from 'vitest';
import { makeSnapshot } from '../test/helpers';
import { toBridgeError } from './bridge';
import { normalizeRoute, parseRoute } from './router';
import { deriveStatus } from './status';

const on = { state: 'on', name: 'cam', reason: null } as const;
const monitoring = (over = {}) =>
  makeSnapshot({ phase: 'MONITORING', devices: { camera: on, mic: { state: 'off', name: 'mic', reason: 'no_consent' } }, ...over });

describe('what the app claims about itself', () => {
  it('never reports collecting while the backend is silent, whatever the last snapshot said', () => {
    const view = deriveStatus(monitoring(), false);
    expect(view.collecting).toBe(false);
    expect(view.tone).toBe('error');
    expect(view.label).toBe('백엔드 응답 없음');
  });

  it('reports normal monitoring only with a live backend and an open camera', () => {
    expect(deriveStatus(monitoring(), true)).toMatchObject({ label: '정상 감지 중', collecting: true, tone: 'success' });
    const cameraOff = monitoring({ devices: { camera: { state: 'off', name: 'cam', reason: null }, mic: { state: 'off', name: null, reason: null } } });
    expect(deriveStatus(cameraOff, true).collecting).toBe(false);
  });

  it('shows hidden or turned eyes and typing as held judgement, never as drowsiness', () => {
    const view = (hold: 'typing' | 'looking_down' | 'turned') => deriveStatus(monitoring({ detection: { level: 'normal', face: 'ok', hold } }), true);
    expect(view('looking_down')).toMatchObject({ label: '아래를 보는 중', tone: 'neutral', collecting: true });
    expect(view('turned')).toMatchObject({ label: '옆을 보는 중', tone: 'neutral', collecting: true });
    expect(view('typing')).toMatchObject({ label: '작업 중', tone: 'success', collecting: true });
    for (const hold of ['typing', 'looking_down', 'turned'] as const) {
      expect(view(hold).label).not.toMatch(/졸음|의심/);
      expect(view(hold).detail).toMatch(/보류|보지 않습니다/);
    }
    // An absent face still wins over a hold, and a snapshot from an older backend has no `hold`.
    expect(deriveStatus(monitoring({ detection: { level: 'normal', face: 'away', hold: 'turned' } }), true).label).toBe('자리 비움 가능');
    const legacy = monitoring({});
    delete (legacy.detection as { hold?: unknown }).hold;
    expect(deriveStatus(legacy, true).label).toBe('정상 감지 중');
  });

  it('holds judgement for an unobservable face instead of calling it drowsiness', () => {
    const unrecognized = deriveStatus(monitoring({ detection: { level: 'normal', face: 'unrecognized', hold: null } }), true);
    expect(unrecognized.label).toBe('얼굴 미인식');
    expect(unrecognized.detail).toMatch(/판정을 보류/);
    const away = deriveStatus(monitoring({ detection: { level: 'suspect', face: 'away', hold: null } }), true);
    expect(away.label).toBe('자리 비움 가능');
  });

  it('labels suspicion, alerting, pause and device error with colour and text', () => {
    expect(deriveStatus(monitoring({ detection: { level: 'suspect', face: 'ok', hold: null } }), true)).toMatchObject({ label: '졸음 의심', tone: 'warning' });
    expect(deriveStatus(monitoring({ phase: 'ALERTING' }), true).tone).toBe('warning');
    expect(deriveStatus(makeSnapshot({ phase: 'PAUSED' }), true)).toMatchObject({ label: '일시정지', collecting: false });
    expect(deriveStatus(makeSnapshot({ phase: 'DEVICE_ERROR' }), true)).toMatchObject({ tone: 'error', collecting: false });
    expect(deriveStatus(makeSnapshot(), true).label).toBe('대기 중');
    expect(deriveStatus(null, true).collecting).toBe(false);
  });
});

describe('hash router', () => {
  it('normalises the forms the main process may send', () => {
    expect(normalizeRoute('#/notes/ev-1')).toBe('/notes/ev-1');
    expect(normalizeRoute('notes/ev-1')).toBe('/notes/ev-1');
    expect(normalizeRoute('/notes/?x=1')).toBe('/notes');
    expect(normalizeRoute('')).toBe('/');
  });

  it('parses screens and entity ids', () => {
    expect(parseRoute('#/')).toMatchObject({ name: 'dashboard', param: null });
    expect(parseRoute('#/notes')).toMatchObject({ name: 'notes' });
    expect(parseRoute('#/notes/ev%2D1')).toMatchObject({ name: 'note', param: 'ev-1' });
    expect(parseRoute('#/history/ses-9')).toMatchObject({ name: 'history', param: 'ses-9' });
    expect(parseRoute('#/history')).toMatchObject({ name: 'history', param: null });
    expect(parseRoute('#/nope')).toMatchObject({ name: 'not_found' });
  });
});

describe('bridge error normalisation', () => {
  it('passes a plain BridgeError through', () => {
    expect(toBridgeError({ status: 409, code: 'invalid_state', message: 'x' })).toEqual({ status: 409, code: 'invalid_state', message: 'x' });
  });

  it('recovers a BridgeError that Electron wrapped into an Error message', () => {
    const wrapped = new Error('Error invoking remote method \'refocus:invoke\': Error: {"status":410,"code":"deletion_scheduled"}');
    expect(toBridgeError(wrapped)).toMatchObject({ status: 410, code: 'deletion_scheduled' });
  });

  it('degrades to a generic bridge error', () => {
    expect(toBridgeError(new Error('boom'))).toEqual({ status: 0, code: 'bridge_error', message: 'boom' });
    expect(toBridgeError(undefined).code).toBe('bridge_error');
  });
});
