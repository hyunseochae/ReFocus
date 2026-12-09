import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import type { ReactNode } from 'react';
import type { BridgeError, CommandName, Commands, Snapshot } from '../shared/contract';
import { call, isSnapshot, toBridgeError, type PayloadArgs } from './bridge';
import type { SnapshotStore, StoreState } from './store';

const StoreContext = createContext<SnapshotStore | null>(null);

export function StoreProvider({ store, children }: { store: SnapshotStore; children: ReactNode }) {
  useEffect(() => store.start(), [store]);
  return <StoreContext.Provider value={store}>{children}</StoreContext.Provider>;
}

function useStore(): SnapshotStore {
  const store = useContext(StoreContext);
  if (!store) throw new Error('StoreProvider is missing');
  return store;
}

export function useStoreState(): StoreState {
  const store = useStore();
  return useSyncExternalStore(store.subscribe, store.getState, store.getState);
}

export interface Api {
  /** Invokes a command; snapshot-shaped results are applied to the store (seq rules still hold). */
  call<K extends CommandName>(name: K, ...payload: PayloadArgs<K>): Promise<Commands[K][1]>;
  refresh(): Promise<void>;
}

export function useApi(): Api {
  const store = useStore();
  return useMemo<Api>(
    () => ({
      async call(name, ...payload) {
        const result = await call(name, ...payload);
        if (isSnapshot(result)) store.accept(result as Snapshot);
        return result;
      },
      refresh: () => store.refresh(),
    }),
    [store],
  );
}

export interface Action {
  pending: boolean;
  error: BridgeError | null;
  /** Runs `fn` unless another run is still in flight (double clicks are dropped, not queued). */
  run<T>(fn: () => Promise<T>): Promise<T | undefined>;
  clearError(): void;
}

export function useAction(): Action {
  const lock = useRef(false);
  const alive = useRef(true);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<BridgeError | null>(null);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const run = useCallback(async <T,>(fn: () => Promise<T>): Promise<T | undefined> => {
    if (lock.current) return undefined;
    lock.current = true;
    setPending(true);
    setError(null);
    try {
      return await fn();
    } catch (e) {
      if (alive.current) setError(toBridgeError(e));
      return undefined;
    } finally {
      lock.current = false;
      if (alive.current) setPending(false);
    }
  }, []);

  const clearError = useCallback(() => setError(null), []);
  return { pending, error, run, clearError };
}

/** Re-renders on an interval while `enabled`, returning `performance.now()`. */
export function useNow(intervalMs: number, enabled: boolean): number {
  const [now, setNow] = useState(() => performance.now());
  useEffect(() => {
    if (!enabled) return;
    setNow(performance.now());
    const id = window.setInterval(() => setNow(performance.now()), intervalMs);
    return () => window.clearInterval(id);
  }, [intervalMs, enabled]);
  return enabled ? now : performance.now();
}

export interface AsyncState<T> {
  data: T | null;
  error: BridgeError | null;
  loading: boolean;
  reload(): void;
}

/** Loads data on mount and whenever `deps` change. Stale responses are ignored. */
export function useAsync<T>(fn: () => Promise<T>, deps: readonly unknown[]): AsyncState<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<BridgeError | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  const fnRef = useRef(fn);
  fnRef.current = fn;

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    fnRef.current().then(
      (value) => {
        if (cancelled) return;
        setData(value);
        setError(null);
        setLoading(false);
      },
      (e: unknown) => {
        if (cancelled) return;
        setError(toBridgeError(e));
        setLoading(false);
      },
    );
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { data, error, loading, reload };
}
