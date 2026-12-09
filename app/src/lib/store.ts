import type { Bridge, BridgeError, Snapshot } from '../shared/contract';
import { toBridgeError } from './bridge';

export interface StoreState {
  snapshot: Snapshot | null;
  /** `now()` reading taken when `snapshot` was accepted — the origin for local interpolation. */
  receivedAt: number;
  /** False after main reports 3 missed heartbeats. While false the UI must not claim "수집 중". */
  backendAlive: boolean;
  loadError: BridgeError | null;
}

export interface SnapshotStore {
  getState(): StoreState;
  subscribe(listener: () => void): () => void;
  /** Applies a snapshot if it is newer than the current one. Returns whether it was applied. */
  accept(next: Snapshot): boolean;
  refresh(): Promise<void>;
  /** Subscribes to bridge events and loads the first snapshot. Returns the unsubscribe function. */
  start(): () => void;
}

export function createSnapshotStore(bridge: Bridge, now: () => number = () => performance.now()): SnapshotStore {
  let state: StoreState = { snapshot: null, receivedAt: 0, backendAlive: true, loadError: null };
  const listeners = new Set<() => void>();
  /** Set after a backend restart: its seq counter starts over, so the next snapshot wins regardless. */
  let acceptAnySeq = false;

  function set(patch: Partial<StoreState>): void {
    state = { ...state, ...patch };
    listeners.forEach((l) => l());
  }

  function accept(next: Snapshot): boolean {
    const current = state.snapshot;
    if (!acceptAnySeq && current !== null && next.seq <= current.seq) return false;
    acceptAnySeq = false;
    set({ snapshot: next, receivedAt: now(), loadError: null });
    return true;
  }

  async function refresh(): Promise<void> {
    try {
      accept(await bridge.invoke('state.get'));
    } catch (e) {
      set({ loadError: toBridgeError(e) });
    }
  }

  function start(): () => void {
    const offs = [
      bridge.on('snapshot', (s) => {
        accept(s);
      }),
      bridge.on('backend', ({ alive }) => {
        const was = state.backendAlive;
        if (alive === was) return;
        set({ backendAlive: alive });
        if (alive) {
          acceptAnySeq = true;
          void refresh();
        }
      }),
    ];
    void refresh();
    return () => offs.forEach((off) => off());
  }

  return {
    getState: () => state,
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    accept,
    refresh,
    start,
  };
}
