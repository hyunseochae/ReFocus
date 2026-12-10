/** Test-only helpers: a scriptable Bridge and a baseline snapshot. */
import { render } from '@testing-library/react';
import type { ReactElement } from 'react';
import type { Bridge, BridgeEvents, CommandName, Snapshot } from '../shared/contract';
import { StoreProvider } from '../lib/hooks';
import { createSnapshotStore, type SnapshotStore } from '../lib/store';

export type Handler = (payload: unknown) => unknown;

export interface FakeBridge extends Bridge {
  calls: { name: CommandName; payload: unknown }[];
  emit<E extends keyof BridgeEvents>(event: E, payload: BridgeEvents[E]): void;
  handlers: Partial<Record<CommandName, Handler>>;
}

export function makeSnapshot(over: Partial<Snapshot> = {}): Snapshot {
  return {
    version: 1,
    seq: 1,
    build: 'release',
    phase: 'IDLE',
    session: null,
    devices: {
      camera: { state: 'off', name: 'cam', reason: null },
      mic: { state: 'off', name: 'mic', reason: null },
    },
    detection: { level: 'normal', face: 'ok', hold: null },
    event: null,
    jobs: [],
    calibration: {
      has_baseline: true,
      device_name: 'cam',
      calibrated_utc: '2026-12-01T05:00:00.000Z',
      running: false,
      step: null,
      elapsed_ms: 0,
      valid_ratio: null,
      last_result: null,
    },
    setup: { onboarded: true, pushover_configured: true, openai_configured: true, mobile_check: 'observed_ok', stt_model: 'ready' },
    storage: { used_bytes: 0, quota_bytes: 2 * 1024 ** 3, free_bytes: 100 * 1024 ** 3, blocked: false, reason: null },
    unseen_notes: 0,
    notice: null,
    errors: [],
    ...over,
  };
}

export function makeBridge(handlers: Partial<Record<CommandName, Handler>> = {}, role: 'main' | 'overlay' | 'check' = 'main'): FakeBridge {
  const listeners = new Map<string, Set<(p: unknown) => void>>();
  const bridge: FakeBridge = {
    role,
    calls: [],
    handlers,
    invoke: (async (name: CommandName, payload?: unknown) => {
      bridge.calls.push({ name, payload });
      const handler = bridge.handlers[name];
      if (!handler) throw { status: 404, code: 'not_found' };
      return handler(payload);
    }) as Bridge['invoke'],
    on(event, listener) {
      const set = listeners.get(event) ?? new Set();
      listeners.set(event, set);
      set.add(listener as (p: unknown) => void);
      return () => set.delete(listener as (p: unknown) => void);
    },
    emit(event, payload) {
      listeners.get(event)?.forEach((l) => l(payload));
    },
  };
  return bridge;
}

/** Renders `ui` with a store that already holds `snapshot`, and installs the bridge globally. */
export function renderWithBridge(ui: ReactElement, bridge: FakeBridge, snapshot: Snapshot): { store: SnapshotStore } & ReturnType<typeof render> {
  if (!bridge.handlers['state.get']) bridge.handlers['state.get'] = () => snapshot;
  window.refocus = bridge;
  const store = createSnapshotStore(bridge);
  store.accept(snapshot);
  const view = render(<StoreProvider store={store}>{ui}</StoreProvider>);
  return { store, ...view };
}

export function callsOf(bridge: FakeBridge, name: CommandName): unknown[] {
  return bridge.calls.filter((c) => c.name === name).map((c) => c.payload);
}
