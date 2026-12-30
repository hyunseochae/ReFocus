import { act, cleanup, fireEvent, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { CheckFrame, Snapshot } from '../shared/contract';
import { deriveStatus } from '../lib/status';
import { callsOf, makeBridge, makeSnapshot, renderWithBridge, type FakeBridge } from '../test/helpers';
import { OpenCheckCard } from './OpenCheckCard';
import { CheckApp } from './CheckApp';
import { deriveCheckStatus, HISTORY_MS, newConfirmations, pushSample, sampleOf, signedDeg, type CheckedFrame, type Sample } from './view';

const flush = () => act(async () => void (await new Promise((r) => setTimeout(r, 0))));

const LIMITS: CheckFrame['limits'] = {
  close_r: 0.35,
  open_r: 0.55,
  suspect_ms: 800,
  confirm_ms: 60_000,
  head_low_deg: 8,
  turned_yaw_deg: 40,
  input_active_ms: 3000,
};

function frame(over: Partial<CheckFrame> = {}, top: Partial<CheckedFrame> = {}): CheckedFrame {
  return {
    valid: true,
    reason: null,
    points: [],
    eyes: [],
    r: 0.75,
    ear: 0.23,
    pitch_deg: 1,
    yaw_deg: 2,
    ...top,
    check: {
      mode: 'dry_run',
      level: 'normal',
      face: 'ok',
      hold: null,
      closed_ms: 0,
      asleep_ms: 0,
      confirmations: 0,
      last_reason: null,
      pitch_down_deg: 1.5,
      input_idle_ms: 10_000,
      cooldown_ms: 0,
      event_open: false,
      sensitivity: 'standard',
      limits: LIMITS,
      ...over,
    },
  };
}

afterEach(() => {
  cleanup();
});

/* ───────── wording and priority ───────── */

describe('what the check window says about a frame', () => {
  it('reports open eyes as normal with the ratio and the closing limit', () => {
    expect(deriveCheckStatus(frame(), null)).toEqual({ tone: 'success', label: '정상 · 눈 뜸', detail: '눈 뜸 비율 0.75 (닫힘 기준 0.35 미만)' });
  });

  it('walks a counted closure from counting to suspect', () => {
    const counting = deriveCheckStatus(frame({ closed_ms: 400 }, { r: 0.06 }), null);
    expect(counting).toMatchObject({ tone: 'warning', label: '눈 감김 세는 중' });
    expect(counting.detail).toContain('0.4초');
    expect(counting.detail).toContain('60초'); // what is confirmed is a minute of it, not two seconds (DEC-054)
    const suspect = deriveCheckStatus(frame({ closed_ms: 1300, asleep_ms: 1300, level: 'suspect' }, { r: 0.06 }), null);
    expect(suspect).toMatchObject({ tone: 'warning', label: '졸음 의심' });
    expect(suspect.detail).toContain('1.3초');
    expect(suspect.detail).toContain('60초');
    expect(suspect.detail).not.toContain('2.0초');
  });

  it('shows held judgement — typing, looking down, turned — and never calls it drowsiness', () => {
    const closed = { r: 0.06 };
    const typing = deriveCheckStatus(frame({ hold: 'typing' }, closed), null);
    const down = deriveCheckStatus(frame({ hold: 'looking_down', asleep_ms: 5000 }, closed), null);
    const turned = deriveCheckStatus(frame({ hold: 'turned' }, { ...closed, valid: false, reason: 'occluded' }), null);
    expect(typing.label).toBe('작업 중');
    expect(down.label).toBe('아래를 보는 중');
    expect(down.detail).toContain('60초');
    expect(down.detail).toContain('지금 5초');
    expect(turned.label).toBe('옆을 보는 중');
    for (const s of [typing, down, turned]) expect(s.label).not.toMatch(/졸음|의심|감김/);
  });

  it('puts a missing face before everything except a fresh confirmation', () => {
    expect(deriveCheckStatus(frame({ face: 'unrecognized', hold: 'turned' }, { valid: false, reason: 'no_face', r: null }), null).label).toBe('얼굴 미인식');
    expect(deriveCheckStatus(frame({ face: 'away' }, { valid: false, reason: 'no_face', r: null }), null).label).toBe('자리 비움 가능');
    expect(deriveCheckStatus(frame({}, { valid: false, reason: 'multi_face', r: null }), null)).toMatchObject({ label: '인식 불안정', detail: expect.stringContaining('둘 이상') });
  });

  it('says plainly whether a confirmation sent an alert', () => {
    const dry = deriveCheckStatus(frame(), { reason: 'eye_closure', mode: 'dry_run' });
    expect(dry).toMatchObject({ tone: 'error', label: '졸음 징후 확정 · 눈 감김 지속' });
    expect(dry.detail).toContain('알림은 보내지 않았습니다');
    const real = deriveCheckStatus(frame({ mode: 'session' }), { reason: 'head_down', mode: 'session' });
    expect(real.label).toBe('졸음 징후 확정 · 고개 숙임 지속');
    expect(real.detail).toContain('알림 단계를 시작했습니다');
    expect(deriveCheckStatus(frame({ mode: 'session', event_open: true }), null).label).toBe('알림 진행 중');
  });
});

describe('history and confirmations', () => {
  it('reads confirmations off the counter and ignores the first frame and resets', () => {
    expect(newConfirmations(null, 3)).toBe(0);
    expect(newConfirmations(3, 3)).toBe(0);
    expect(newConfirmations(3, 4)).toBe(1);
    expect(newConfirmations(3, 6)).toBe(3);
    expect(newConfirmations(5, 0)).toBe(0);
  });

  it('classifies samples and keeps only the last minute', () => {
    expect(sampleOf(frame(), 0).state).toBe('open');
    expect(sampleOf(frame({ closed_ms: 300 }, { r: 0.05 }), 0).state).toBe('closed');
    expect(sampleOf(frame({ hold: 'looking_down' }, { r: 0.05 }), 0).state).toBe('hold');
    expect(sampleOf(frame({ face: 'unrecognized' }, { valid: false, r: null }), 0).state).toBe('lost');
    const history: Sample[] = [];
    for (let t = 0; t <= HISTORY_MS + 5000; t += 1000) pushSample(history, sampleOf(frame(), t));
    expect(history[0]!.t).toBe(5000);
    expect(history.at(-1)!.t).toBe(HISTORY_MS + 5000);
  });

  it('formats angles with a sign so "lowered" and "raised" cannot be confused', () => {
    expect(signedDeg(6.04)).toBe('+6.0°');
    expect(signedDeg(-3.26)).toBe('-3.3°');
    expect(signedDeg(0)).toBe('0.0°');
    expect(signedDeg(null)).toBe('—');
  });
});

/* ───────── the window ───────── */

function open(snapshot: Snapshot, handlers: Parameters<typeof makeBridge>[0] = {}): FakeBridge {
  const bridge = makeBridge(handlers, 'check');
  renderWithBridge(<CheckApp />, bridge, snapshot);
  return bridge;
}

/** The judgement pill and the mode pill. Their texts also appear elsewhere (guide table, switch), so query by place. */
const judgement = () => document.querySelector('.check-status .pill')?.textContent ?? null;
const mode = () => document.querySelector('.checkwin__head .pill')?.textContent ?? null;

const checking = (seq = 2) => makeSnapshot({ seq, phase: 'CHECKING', devices: { camera: { state: 'on', name: 'cam', reason: null }, mic: { state: 'off', name: 'mic', reason: null } } });

describe('detection check window', () => {
  it('starts one dry run when opened with no session, and shows the judgement of each frame', async () => {
    const bridge = open(makeSnapshot(), { 'check.start': () => checking() });
    await flush();
    expect(callsOf(bridge, 'check.start')).toHaveLength(1);
    expect(mode()).toBe('시험 모드 · 알림 없음');
    expect(judgement()).toBeNull();
    expect(screen.getAllByText(/프레임을 기다리는 중/).length).toBeGreaterThan(0);

    await act(async () => bridge.emit('preview', frame()));
    expect(judgement()).toBe('정상 · 눈 뜸');
    expect(screen.getByText('0.75')).toBeTruthy();
    expect(screen.getByText('+1.5°')).toBeTruthy();
    expect(screen.getByText(/이 창을 연 뒤로 확정된 졸음 징후가 없습니다/)).toBeTruthy();
  });

  it('logs a confirmation with the values the detector saw at that moment', async () => {
    const bridge = open(makeSnapshot(), { 'check.start': () => checking() });
    await flush();
    await act(async () => bridge.emit('preview', frame({ confirmations: 0 })));
    await act(async () =>
      bridge.emit('preview', frame({ confirmations: 1, last_reason: 'eye_closure', closed_ms: 2050, level: 'suspect', pitch_down_deg: 6 }, { r: 0.06, yaw_deg: -3 })),
    );
    expect(judgement()).toBe('졸음 징후 확정 · 눈 감김 지속');
    expect(screen.getByText(/알림은 보내지 않았습니다/)).toBeTruthy();
    expect(screen.getByText('시험 · 알림 없음')).toBeTruthy();
    expect(screen.getByText(/그 순간: 눈 뜸 비율 0\.06 · 고개 숙임 \+6\.0° · 좌우 -3\.0°/)).toBeTruthy();
  });

  it('shows the camera image under the points while frames carry one, and takes it away otherwise', async () => {
    const bridge = open(makeSnapshot(), { 'check.start': () => checking() });
    await flush();
    const image = () => document.querySelector<HTMLImageElement>('.landmark-image')!;
    expect(image().hidden).toBe(true);
    await act(async () => bridge.emit('preview', frame({}, { image: 'data:image/jpeg;base64,AAAA' })));
    expect(image().hidden).toBe(false);
    expect(image().getAttribute('src')).toBe('data:image/jpeg;base64,AAAA');
    // A frame without an image (camera told to stop sending, or none available): no old face stays up.
    await act(async () => bridge.emit('preview', frame()));
    expect(image().hidden).toBe(true);
    expect(image().hasAttribute('src')).toBe(false);
    expect(screen.getByText(/저장하거나 PC 밖으로 보내지 않습니다/)).toBeTruthy();
  });

  it('ignores preview frames that carry no judgement (e.g. a calibration running elsewhere)', async () => {
    const bridge = open(makeSnapshot(), { 'check.start': () => checking() });
    await flush();
    await act(async () => bridge.emit('preview', { valid: true, reason: null, points: [], eyes: [], r: 1, ear: 0.3, pitch_deg: 0 }));
    expect(judgement()).toBeNull();
  });

  it('does not open the camera without a baseline; it sends the user to calibration instead', async () => {
    const noBaseline = makeSnapshot();
    noBaseline.calibration.has_baseline = false;
    const bridge = open(noBaseline, { 'window.show_main': () => ({ ok: true }) });
    await flush();
    expect(callsOf(bridge, 'check.start')).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: '메인 창에서 보정하기' }));
    await flush();
    expect(callsOf(bridge, 'window.show_main')).toEqual([{ route: '/calibration' }]);
  });

  it('attaches to a running session and says that alerts are real', async () => {
    const monitoring = makeSnapshot({ phase: 'MONITORING' });
    const bridge = open(monitoring, { 'check.start': () => monitoring });
    await flush();
    expect(callsOf(bridge, 'check.start').length).toBeGreaterThanOrEqual(1);
    expect(mode()).toBe('학습 세션 중 · 실제 판정');
    expect(screen.getByText(/알림이 실제로 나갑니다/)).toBeTruthy();
  });

  it('stops on request and never restarts the camera by itself', async () => {
    const idle = makeSnapshot({ seq: 3 });
    const bridge = open(makeSnapshot(), { 'check.start': () => checking(), 'check.stop': () => idle });
    await flush();
    fireEvent.click(screen.getByRole('button', { name: '시험 끄기 (카메라 닫기)' }));
    await flush();
    expect(callsOf(bridge, 'check.stop')).toHaveLength(1);
    expect(mode()).toBe('꺼짐');
    await flush();
    expect(callsOf(bridge, 'check.start')).toHaveLength(1); // still only the one from opening
    expect(screen.getByRole('button', { name: '시험 시작' })).toBeTruthy();
  });

  it('explains a paused session instead of showing a stale judgement', async () => {
    const bridge = open(makeSnapshot({ phase: 'PAUSED' }));
    await flush();
    expect(callsOf(bridge, 'check.start')).toHaveLength(0);
    expect(screen.getByText(/일시정지 상태라 카메라가 닫혀 있습니다/)).toBeTruthy();
  });

  it('can be kept above other apps', async () => {
    const bridge = open(makeSnapshot(), { 'check.start': () => checking(), 'window.check_pin': () => ({ ok: true }) });
    await flush();
    fireEvent.click(screen.getByRole('switch', { name: '항상 위에 두기' }));
    await flush();
    expect(callsOf(bridge, 'window.check_pin')).toEqual([{ on: true }]);
  });
});

describe('entry points and status of a dry run', () => {
  it('opens the separate window from the dashboard card', async () => {
    const bridge = makeBridge({ 'window.show_check': () => ({ ok: true }) });
    renderWithBridge(<OpenCheckCard sessionRunning={false} />, bridge, makeSnapshot());
    fireEvent.click(screen.getByRole('button', { name: '감지 확인 창 열기' }));
    await flush();
    expect(callsOf(bridge, 'window.show_check')).toHaveLength(1);
  });

  it('is never reported as collecting: nothing is recorded during a dry run', () => {
    expect(deriveStatus(checking(), true)).toMatchObject({ label: '감지 확인 중', collecting: false, tone: 'primary' });
  });
});
