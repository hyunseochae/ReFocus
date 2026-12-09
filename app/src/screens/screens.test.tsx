import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { NoteDetail as NoteDetailData, Snapshot } from '../shared/contract';
import { callsOf, makeBridge, makeSnapshot, renderWithBridge } from '../test/helpers';
import { Dashboard } from './Dashboard';
import { AwakeValue } from './History';
import { NoteDetail } from './NoteDetail';
import { KEY_GUARD, OverlayApp } from './Overlay';

const flush = () => act(async () => void (await new Promise((r) => setTimeout(r, 0))));

beforeEach(() => {
  window.location.hash = '#/';
});

afterEach(() => {
  cleanup();
});

/* ───────── S13 ───────── */

describe('S13 awake time', () => {
  it('shows an empty value with "확인되지 않음" for NULL — never 0', () => {
    const { container } = render(<AwakeValue awakeMs={null} />);
    expect(container.textContent).toContain('—');
    expect(container.textContent).toContain('확인되지 않음');
    expect(container.textContent).not.toMatch(/0/);
  });

  it('shows the duration when the reaction was confirmed', () => {
    const { container } = render(<AwakeValue awakeMs={35_000} />);
    expect(container.textContent).toBe('35초');
  });
});

/* ───────── S04 ───────── */

describe('S04 start', () => {
  it('opens exactly one session on a double click and defaults to detection-only', async () => {
    let resolve: (s: Snapshot) => void = () => undefined;
    const bridge = makeBridge({
      'settings.get': () => ({ buffer_min: 10 }),
      'session.start': () => new Promise<Snapshot>((r) => (resolve = r)),
    });
    const snapshot = makeSnapshot();
    renderWithBridge(<Dashboard snapshot={snapshot} />, bridge, snapshot);

    const button = screen.getByRole('button', { name: '학습 시작' });
    fireEvent.click(button);
    fireEvent.click(button);
    await flush();

    expect(callsOf(bridge, 'session.start')).toEqual([{ recording: 'unknown', external_summary: false }]);
    expect((button as HTMLButtonElement).disabled).toBe(true);
    await act(async () => resolve(makeSnapshot({ seq: 2 })));
  });

  it('keeps external summary off unless recording is permitted and the toggle is turned on', async () => {
    const bridge = makeBridge({
      'settings.get': () => ({ buffer_min: 10 }),
      'session.start': () => makeSnapshot({ seq: 2 }),
    });
    const snapshot = makeSnapshot();
    renderWithBridge(<Dashboard snapshot={snapshot} />, bridge, snapshot);

    const toggle = screen.getByRole('switch');
    expect((toggle as HTMLButtonElement).disabled).toBe(true);
    expect(toggle.getAttribute('aria-checked')).toBe('false');

    fireEvent.click(screen.getByRole('radio', { name: /허가받았어요/ }));
    expect((toggle as HTMLButtonElement).disabled).toBe(false);
    expect(toggle.getAttribute('aria-checked')).toBe('false'); // still default OFF
    expect(screen.queryByRole('note', { name: '외부 요약 안내' })).toBeNull();

    fireEvent.click(toggle);
    const disclosure = screen.getByRole('note', { name: '외부 요약 안내' });
    expect(disclosure.textContent).toMatch(/OpenAI/);
    expect(disclosure.textContent).toMatch(/전사 텍스트와 구간 ID만/);
    expect(disclosure.textContent).toMatch(/회수/);

    fireEvent.click(screen.getByRole('button', { name: '학습 시작' }));
    await flush();
    expect(callsOf(bridge, 'session.start')).toEqual([{ recording: 'permitted', external_summary: true }]);
  });

  it('goes to calibration instead of starting when there is no baseline', async () => {
    const bridge = makeBridge({ 'settings.get': () => ({ buffer_min: 10 }) });
    const snapshot = makeSnapshot({ calibration: { ...makeSnapshot().calibration, has_baseline: false } });
    renderWithBridge(<Dashboard snapshot={snapshot} />, bridge, snapshot);

    fireEvent.click(screen.getByRole('button', { name: '보정하고 시작하기' }));
    await flush();
    expect(callsOf(bridge, 'session.start')).toHaveLength(0);
    expect(window.location.hash).toBe('#/calibration');
  });
});

/* ───────── S05 ───────── */

describe('S05 in progress', () => {
  const session = {
    sid: 's1',
    started_utc: '2026-12-09T04:30:00.000Z',
    active_ms: 60_000,
    ticking: true,
    recording: 'permitted' as const,
    external_summary: false,
    pause_reason: null,
    event_count: 0,
    buffer_min: 10 as const,
  };
  const live = {
    camera: { state: 'on' as const, name: 'cam', reason: null },
    mic: { state: 'on' as const, name: 'mic', reason: null },
  };

  it('states that the shown state is not an assessment of sleep or achievement', () => {
    const snapshot = makeSnapshot({ phase: 'MONITORING', session, devices: live });
    renderWithBridge(<Dashboard snapshot={snapshot} />, makeBridge(), snapshot);
    expect(screen.getByText(/수면이나 학습 성취에 대한 평가가 아닙니다/)).toBeTruthy();
    expect(screen.getAllByText('정상 감지 중').length).toBeGreaterThan(0);
  });

  it('does not claim to be collecting once the backend stops answering', async () => {
    const snapshot = makeSnapshot({ phase: 'MONITORING', session, devices: live });
    const bridge = makeBridge();
    renderWithBridge(<Dashboard snapshot={snapshot} />, bridge, snapshot);
    await flush();
    act(() => bridge.emit('backend', { alive: false }));
    expect(screen.queryByText('정상 감지 중')).toBeNull();
    expect(screen.getByText('백엔드 응답 없음')).toBeTruthy();
    expect(screen.getAllByText('확인 불가').length).toBe(2);
  });

  it('requires a manual resume after a no-response pause and recommends rest', () => {
    const snapshot = makeSnapshot({
      phase: 'PAUSED',
      session: { ...session, ticking: false, pause_reason: 'no_response' },
      notice: { code: 'rest_recommended', since_utc: '2026-12-09T05:00:00.000Z' },
    });
    renderWithBridge(<Dashboard snapshot={snapshot} />, makeBridge(), snapshot);
    expect(screen.getByText(/60초 동안 반응이 없어/)).toBeTruthy();
    expect(screen.getByText(/휴식을 권장합니다/)).toBeTruthy();
    expect(screen.getByRole('button', { name: '재개' })).toBeTruthy();
  });
});

/* ───────── S09 ───────── */

describe('S09 overlay', () => {
  const alerting = (pc_alert: boolean) =>
    makeSnapshot({
      phase: 'ALERTING',
      session: {
        sid: 's1',
        started_utc: '2026-12-09T04:30:00.000Z',
        active_ms: 1000,
        ticking: true,
        recording: 'permitted',
        external_summary: false,
        pause_reason: null,
        event_count: 1,
        buffer_min: 10,
      },
      event: {
        eid: 'ev-1',
        detected_utc: '2026-12-09T05:00:00.000Z',
        elapsed_ms: 24_000,
        reason: 'eye_closure',
        stages: { mobile_1: 'requested', mobile_2: 'requested', pc: pc_alert ? 'shown' : 'scheduled' },
        pc_alert,
      },
    });

  it('renders nothing until the PC stage is active', () => {
    const snapshot = alerting(false);
    const { container } = renderWithBridge(<OverlayApp />, makeBridge({}, 'overlay'), snapshot);
    expect(container.innerHTML).toBe('');
  });

  it('ignores keys pressed right as the alert appears, but never delays a mouse click', async () => {
    KEY_GUARD.ms = 60_000;
    try {
      const snapshot = alerting(true);
      const bridge = makeBridge({ 'event.ack': () => snapshot }, 'overlay');
      renderWithBridge(<OverlayApp />, bridge, snapshot);
      for (const init of [{ key: 'Enter', code: 'Enter' }, { key: ' ', code: 'Space' }, { key: 'f', code: 'KeyF' }, { key: 'Escape', code: 'Escape' }]) {
        const sent = fireEvent.keyDown(screen.getByRole('button', { name: /깨어 있어요/ }), init);
        expect(sent).toBe(false); // default prevented: the focused button is not activated either
      }
      await flush();
      expect(callsOf(bridge, 'event.ack')).toHaveLength(0);
      fireEvent.click(screen.getByRole('button', { name: /오탐이에요/ }));
      await flush();
      expect((callsOf(bridge, 'event.ack') as { reason: string }[]).map((a) => a.reason)).toEqual(['false_alarm']);
    } finally {
      KEY_GUARD.ms = 0;
    }
  });

  it('maps Enter / F / Esc to awake / false_alarm / stop with a fresh command_id each time', async () => {
    KEY_GUARD.ms = 0;
    const snapshot = alerting(true);
    const bridge = makeBridge({ 'event.ack': () => snapshot }, 'overlay');
    renderWithBridge(<OverlayApp />, bridge, snapshot);
    expect(screen.getByRole('alertdialog')).toBeTruthy();

    fireEvent.keyDown(document.body, { key: 'Enter', code: 'Enter' });
    await flush();
    fireEvent.keyDown(document.body, { key: 'ㄹ', code: 'KeyF' }); // Hangul IME layout still hits KeyF
    await flush();
    fireEvent.keyDown(document.body, { key: 'Escape', code: 'Escape' });
    await flush();

    const acks = callsOf(bridge, 'event.ack') as { eid: string; reason: string; command_id: string }[];
    expect(acks.map((a) => a.reason)).toEqual(['awake', 'false_alarm', 'stop']);
    expect(acks.every((a) => a.eid === 'ev-1')).toBe(true);
    expect(new Set(acks.map((a) => a.command_id)).size).toBe(3);
    expect(acks.every((a) => a.command_id.length >= 8)).toBe(true);
  });

  it('disables the actions and drops further presses while one is pending', async () => {
    KEY_GUARD.ms = 0;
    const snapshot = alerting(true);
    let resolve: (s: Snapshot) => void = () => undefined;
    const bridge = makeBridge({ 'event.ack': () => new Promise<Snapshot>((r) => (resolve = r)) }, 'overlay');
    renderWithBridge(<OverlayApp />, bridge, snapshot);

    fireEvent.click(screen.getByRole('button', { name: /깨어 있어요/ }));
    await flush();
    fireEvent.keyDown(document.body, { key: 'Escape', code: 'Escape' });
    fireEvent.click(screen.getByRole('button', { name: /오탐이에요/ }));
    await flush();

    expect(callsOf(bridge, 'event.ack')).toHaveLength(1);
    for (const b of screen.getAllByRole('button')) expect((b as HTMLButtonElement).disabled).toBe(true);
    await act(async () => resolve(snapshot));
  });

  it('is static and names no lecture: no audio, no animation classes', () => {
    const snapshot = alerting(true);
    const { container } = renderWithBridge(<OverlayApp />, makeBridge({}, 'overlay'), snapshot);
    expect(container.querySelector('audio, video')).toBeNull();
    expect(container.innerHTML).not.toMatch(/blink|pulse|animate/i);
  });
});

/* ───────── S12 ───────── */

describe('S12 evidence navigation', () => {
  const detail: NoteDetailData = {
    eid: 'ev-1',
    sid: 's1',
    title: '노트',
    detected_utc: '2026-12-09T05:00:00.000Z',
    duration_ms: 120_000,
    status: 'ready',
    variant: 'full',
    seen: false,
    job: null,
    model: 'm',
    clip: { cid: 'c1', duration_ms: 120_000, start_utc: '2026-12-09T04:58:00.000Z', detected_at_ms: 100_000, gaps: [{ at_ms: 50_000, duration_ms: 3_000 }], partial: false, audio_url: 'refocus-media://clip/c1' },
    segments: [
      { seg_id: 'a', t0: 4_000, t1: 19_000, text: '첫 번째 발화', flag: 'ok' },
      { seg_id: 'b', t0: 72_000, t1: 94_000, text: '두 번째 발화', flag: 'uncertain' },
    ],
    note: {
      topic: { text: '주제 문장', evidence: ['a'] },
      summary: [{ text: '요약 문장', evidence: ['b', 'ghost'] }],
      concepts: [],
      terms: [],
      principles: [],
      examples: [],
      prerequisites: [],
    },
    hidden_count: 2,
  };

  let currentTime = 0;
  const play = vi.fn(() => Promise.resolve());

  beforeEach(() => {
    currentTime = 0;
    play.mockClear();
    Object.defineProperty(HTMLMediaElement.prototype, 'readyState', { configurable: true, get: () => 4 });
    Object.defineProperty(HTMLMediaElement.prototype, 'currentTime', {
      configurable: true,
      get: () => currentTime,
      set: (v: number) => {
        currentTime = v;
      },
    });
    HTMLMediaElement.prototype.play = play as unknown as HTMLMediaElement['play'];
    HTMLMediaElement.prototype.pause = vi.fn();
  });

  it('moves the transcript highlight and the audio position together and marks the note seen', async () => {
    const bridge = makeBridge({ 'notes.get': () => detail, 'notes.mark_seen': () => ({ ok: true }) });
    const snapshot = makeSnapshot();
    renderWithBridge(<NoteDetail eid="ev-1" snapshot={snapshot} />, bridge, snapshot);
    await waitFor(() => expect(screen.getByText('요약 문장')).toBeTruthy());

    expect(callsOf(bridge, 'notes.mark_seen')).toEqual([{ eid: 'ev-1' }]);
    // the unknown evidence id produced no chip; hidden items are announced
    expect(screen.getAllByRole('button', { name: /근거 구간/ })).toHaveLength(2);
    expect(screen.getByText(/근거를 확인할 수 없는 항목 2개는 숨겼습니다/)).toBeTruthy();
    // uncertain segment and gap are labelled, the detection point is marked
    expect(screen.getByText('인식 불확실')).toBeTruthy();
    expect(screen.getByText(/음성 누락 약 3초/)).toBeTruthy();
    expect(screen.getByText(/졸음 징후 감지 지점 · 01:40/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '근거 구간 01:12로 이동해 원음 재생' }));
    expect(currentTime).toBe(72);
    expect(play).toHaveBeenCalledTimes(1);
    const row = screen.getByText('두 번째 발화').closest('button');
    expect(row?.getAttribute('aria-current')).toBe('true');

    // clicking a transcript segment seeks too
    fireEvent.click(screen.getByText('첫 번째 발화'));
    expect(currentTime).toBe(4);
    expect(play).toHaveBeenCalledTimes(2);
  });

  it('offers transcript and audio only, with the reason, when there is no summary', async () => {
    const bridge = makeBridge({
      'notes.get': () => ({ ...detail, variant: 'transcript_only', note: null, hidden_count: 0, seen: true }),
    });
    const snapshot = makeSnapshot();
    renderWithBridge(<NoteDetail eid="ev-1" snapshot={snapshot} />, bridge, snapshot);
    await waitFor(() => expect(screen.getByText('원문과 원음만 제공합니다')).toBeTruthy());
    expect(screen.getByText(/외부 요약을 허가하지 않아/)).toBeTruthy();
    expect(screen.queryAllByRole('button', { name: /근거 구간/ })).toHaveLength(0);
    expect(screen.getByText('첫 번째 발화')).toBeTruthy();
    expect(callsOf(bridge, 'notes.mark_seen')).toHaveLength(0);
  });

  it('explains a note whose deletion is scheduled (410)', async () => {
    const bridge = makeBridge({
      'notes.get': () => {
        throw { status: 410, code: 'deletion_scheduled' };
      },
    });
    const snapshot = makeSnapshot();
    renderWithBridge(<NoteDetail eid="ev-1" snapshot={snapshot} />, bridge, snapshot);
    await waitFor(() => expect(screen.getByText('삭제가 예약된 노트입니다')).toBeTruthy());
  });
});
