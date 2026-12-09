import { describe, expect, it } from 'vitest';
import { makeBridge, makeSnapshot } from '../test/helpers';
import { createSnapshotStore } from './store';

const flush = () => new Promise((r) => setTimeout(r, 0));

describe('snapshot store', () => {
  it('loads the first snapshot with state.get on start and subscribes to events', async () => {
    const bridge = makeBridge({ 'state.get': () => makeSnapshot({ seq: 7 }) });
    const store = createSnapshotStore(bridge);
    const stop = store.start();
    await flush();
    expect(bridge.calls.map((c) => c.name)).toEqual(['state.get']);
    expect(store.getState().snapshot?.seq).toBe(7);

    bridge.emit('snapshot', makeSnapshot({ seq: 8, phase: 'MONITORING' }));
    expect(store.getState().snapshot?.phase).toBe('MONITORING');
    stop();
    bridge.emit('snapshot', makeSnapshot({ seq: 9, phase: 'PAUSED' }));
    expect(store.getState().snapshot?.seq).toBe(8);
  });

  it('ignores snapshots whose seq is not newer than the current one', () => {
    const store = createSnapshotStore(makeBridge());
    expect(store.accept(makeSnapshot({ seq: 5, phase: 'MONITORING' }))).toBe(true);
    expect(store.accept(makeSnapshot({ seq: 5, phase: 'PAUSED' }))).toBe(false);
    expect(store.accept(makeSnapshot({ seq: 3, phase: 'IDLE' }))).toBe(false);
    expect(store.getState().snapshot?.phase).toBe('MONITORING');
    expect(store.accept(makeSnapshot({ seq: 6, phase: 'PAUSED' }))).toBe(true);
    expect(store.getState().snapshot?.phase).toBe('PAUSED');
  });

  it('records when a snapshot was accepted so counters can be interpolated from it', () => {
    let clock = 100;
    const store = createSnapshotStore(makeBridge(), () => clock);
    store.accept(makeSnapshot({ seq: 1 }));
    expect(store.getState().receivedAt).toBe(100);
    clock = 250;
    store.accept(makeSnapshot({ seq: 1 })); // stale → origin unchanged
    expect(store.getState().receivedAt).toBe(100);
    store.accept(makeSnapshot({ seq: 2 }));
    expect(store.getState().receivedAt).toBe(250);
  });

  it('tracks backend liveness and re-reads state after a restart, even if seq started over', async () => {
    let next = makeSnapshot({ seq: 40 });
    const bridge = makeBridge({ 'state.get': () => next });
    const store = createSnapshotStore(bridge);
    store.start();
    await flush();
    expect(store.getState().snapshot?.seq).toBe(40);

    bridge.emit('backend', { alive: false });
    expect(store.getState().backendAlive).toBe(false);

    next = makeSnapshot({ seq: 2, phase: 'IDLE' }); // a restarted backend counts from the beginning
    bridge.emit('backend', { alive: true });
    await flush();
    expect(store.getState().backendAlive).toBe(true);
    expect(store.getState().snapshot?.seq).toBe(2);
    // …and from there the normal rule applies again
    expect(store.accept(makeSnapshot({ seq: 2 }))).toBe(false);
    expect(store.accept(makeSnapshot({ seq: 3 }))).toBe(true);
  });

  it('keeps a load error when state.get fails', async () => {
    const bridge = makeBridge({
      'state.get': () => {
        throw { status: 503, code: 'backend_down' };
      },
    });
    const store = createSnapshotStore(bridge);
    store.start();
    await flush();
    expect(store.getState().snapshot).toBeNull();
    expect(store.getState().loadError).toEqual({ status: 503, code: 'backend_down', message: undefined });
  });

  it('notifies subscribers on change only', () => {
    const store = createSnapshotStore(makeBridge());
    let n = 0;
    store.subscribe(() => (n += 1));
    store.accept(makeSnapshot({ seq: 1 }));
    store.accept(makeSnapshot({ seq: 1 }));
    expect(n).toBe(1);
  });
});
