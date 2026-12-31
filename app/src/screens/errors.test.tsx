/** S15 — which entries of the error list go away by being read, and which do not (DEC-057). */
import { act, cleanup, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { toApiCall } from '../../electron/routes';
import { Sidebar } from '../components/Sidebar';
import { StoreProvider } from '../lib/hooks';
import { parseRoute } from '../lib/router';
import type { AppError } from '../shared/contract';
import { callsOf, makeBridge, makeSnapshot, renderWithBridge } from '../test/helpers';
import { Errors } from './Errors';

const flush = () => act(async () => void (await new Promise((r) => setTimeout(r, 0))));

const CRASH: AppError = { code: 'crash_recovered', since_utc: '2026-12-31T08:42:39.000Z', detail: null };
const CAMERA: AppError = { code: 'camera_disconnected', since_utc: '2026-12-31T08:50:00.000Z', detail: 'disconnected' };

function setVisibility(state: 'visible' | 'hidden') {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state });
  document.dispatchEvent(new Event('visibilitychange'));
}

afterEach(() => {
  cleanup();
  setVisibility('visible');
});

describe('S15 reading a report', () => {
  it('acknowledges the crash report once when the screen is opened, and keeps it on the page', async () => {
    const bridge = makeBridge({ 'errors.dismiss': () => ({ ok: true }) });
    const before = makeSnapshot({ errors: [CRASH] });
    const { store, rerender } = renderWithBridge(<Errors snapshot={before} />, bridge, before);
    await flush();

    expect(callsOf(bridge, 'errors.dismiss')).toEqual([{ code: 'crash_recovered' }]);
    expect(screen.getByText('확인 필요')).toBeTruthy(); // the backend has not answered with a new list yet

    // The backend lets go of the entry: the list is empty, the sidebar count is gone.
    const after = makeSnapshot({ seq: 2, errors: [] });
    rerender(
      <StoreProvider store={store}>
        <Errors snapshot={after} />
      </StoreProvider>,
    );
    await flush();
    expect(screen.getByText('지난번에 앱이 비정상 종료되었습니다')).toBeTruthy(); // still readable on this visit
    expect(screen.getByText('확인함')).toBeTruthy();
    expect(screen.queryByText('확인 필요')).toBeNull();
    expect(screen.queryByText('현재 감지된 문제가 없습니다')).toBeNull();
    expect(callsOf(bridge, 'errors.dismiss')).toHaveLength(1); // not asked again
  });

  it('is gone on the next visit', async () => {
    const bridge = makeBridge({ 'errors.dismiss': () => ({ ok: true }) });
    const after = makeSnapshot({ seq: 2, errors: [] });
    renderWithBridge(<Errors snapshot={after} />, bridge, after);
    await flush();
    expect(screen.getByText('현재 감지된 문제가 없습니다')).toBeTruthy();
    expect(callsOf(bridge, 'errors.dismiss')).toHaveLength(0);
  });

  it('does not read away a problem that still stands', async () => {
    const bridge = makeBridge({ 'errors.dismiss': () => ({ ok: true }) });
    const snapshot = makeSnapshot({ errors: [CAMERA] });
    renderWithBridge(<Errors snapshot={snapshot} />, bridge, snapshot);
    await flush();
    expect(callsOf(bridge, 'errors.dismiss')).toHaveLength(0);
    expect(screen.getByText('조치 필요')).toBeTruthy();
    expect(screen.queryByText('확인함')).toBeNull();
  });

  it('acknowledges only the report when a standing problem is listed next to it', async () => {
    const bridge = makeBridge({ 'errors.dismiss': () => ({ ok: true }) });
    const snapshot = makeSnapshot({ errors: [CAMERA, CRASH] });
    renderWithBridge(<Errors snapshot={snapshot} />, bridge, snapshot);
    await flush();
    expect(callsOf(bridge, 'errors.dismiss')).toEqual([{ code: 'crash_recovered' }]);
  });

  it('waits for the window to be on screen: a window hidden to the tray shows nothing to anybody', async () => {
    setVisibility('hidden');
    const bridge = makeBridge({ 'errors.dismiss': () => ({ ok: true }) });
    const snapshot = makeSnapshot({ errors: [CRASH] });
    renderWithBridge(<Errors snapshot={snapshot} />, bridge, snapshot);
    await flush();
    expect(callsOf(bridge, 'errors.dismiss')).toHaveLength(0);

    act(() => setVisibility('visible'));
    await flush();
    expect(callsOf(bridge, 'errors.dismiss')).toEqual([{ code: 'crash_recovered' }]);
  });

  it('leaves the entry listed when the backend does not answer', async () => {
    const bridge = makeBridge({
      'errors.dismiss': () => {
        throw { status: 503, code: 'backend_down' };
      },
    });
    const snapshot = makeSnapshot({ errors: [CRASH] });
    renderWithBridge(<Errors snapshot={snapshot} />, bridge, snapshot);
    await flush();
    expect(screen.getByText('확인 필요')).toBeTruthy();
    expect(screen.queryByText('확인함')).toBeNull();
  });
});

describe('sidebar count of 오류·연결', () => {
  const route = parseRoute('#/');

  it('shows the count while the report is listed and "문제 없음" once it has been read', () => {
    const listed = makeSnapshot({ errors: [CRASH] });
    const bridge = makeBridge();
    const { store, rerender } = renderWithBridge(<Sidebar snapshot={listed} route={route} backendAlive />, bridge, listed);
    expect(screen.getByLabelText('해결할 문제 1건').textContent).toBe('1');

    const read = makeSnapshot({ seq: 2, errors: [] });
    rerender(
      <StoreProvider store={store}>
        <Sidebar snapshot={read} route={route} backendAlive />
      </StoreProvider>,
    );
    expect(screen.queryByLabelText(/해결할 문제/)).toBeNull();
    expect(screen.getByText('문제 없음')).toBeTruthy();
  });
});

describe("command 'errors.dismiss'", () => {
  it('maps to one fixed route and refuses anything that is not a plain code', () => {
    expect(toApiCall('errors.dismiss', { code: 'crash_recovered' })).toEqual({ method: 'POST', path: '/errors/crash_recovered/dismiss' });
    expect(() => toApiCall('errors.dismiss', { code: '../state' })).toThrow();
    expect(() => toApiCall('errors.dismiss', {})).toThrow();
  });
});
