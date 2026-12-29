import { useSyncExternalStore } from 'react';

export type RouteName =
  | 'dashboard'
  | 'welcome'
  | 'setup'
  | 'calibration'
  | 'recovery'
  | 'notes'
  | 'note'
  | 'history'
  | 'pet'
  | 'settings'
  | 'errors'
  | 'overlay'
  | 'not_found';

export interface Route {
  name: RouteName;
  /** Normalised path, e.g. `/notes/ev_12`. */
  path: string;
  /** Session id (sid) for both `note` and `history`. */
  param: string | null;
}

/** Accepts `#/notes/x`, `/notes/x`, `notes/x` and returns `/notes/x`. Query strings are dropped. */
export function normalizeRoute(input: string | null | undefined): string {
  let p = (input ?? '').trim();
  if (p.startsWith('#')) p = p.slice(1);
  const q = p.indexOf('?');
  if (q !== -1) p = p.slice(0, q);
  if (!p.startsWith('/')) p = `/${p}`;
  if (p.length > 1 && p.endsWith('/')) p = p.slice(0, -1);
  return p;
}

export function parseRoute(input: string | null | undefined): Route {
  const path = normalizeRoute(input);
  const parts = path.split('/').filter(Boolean);
  const head = parts[0];
  const rawParam = parts[1];
  let param: string | null = null;
  if (rawParam !== undefined) {
    try {
      param = decodeURIComponent(rawParam);
    } catch {
      param = rawParam;
    }
  }
  if (head === undefined) return { name: 'dashboard', path: '/', param: null };
  switch (head) {
    case 'dashboard':
      return { name: 'dashboard', path: '/', param: null };
    case 'welcome':
    case 'setup':
    case 'calibration':
    case 'recovery':
    case 'pet':
    case 'settings':
    case 'errors':
    case 'overlay':
      return { name: head, path: `/${head}`, param: null };
    case 'notes':
      return param ? { name: 'note', path, param } : { name: 'notes', path: '/notes', param: null };
    case 'history':
      return { name: 'history', path: param ? path : '/history', param };
    default:
      return { name: 'not_found', path, param: null };
  }
}

function subscribe(listener: () => void): () => void {
  window.addEventListener('hashchange', listener);
  return () => window.removeEventListener('hashchange', listener);
}

function currentHash(): string {
  return window.location.hash;
}

export function useRoute(): Route {
  const hash = useSyncExternalStore(subscribe, currentHash, () => '');
  return parseRoute(hash);
}

export function navigate(path: string, opts: { replace?: boolean } = {}): void {
  const target = `#${normalizeRoute(path)}`;
  if (window.location.hash === target) return;
  if (opts.replace) {
    const url = `${window.location.pathname}${window.location.search}${target}`;
    window.history.replaceState(null, '', url);
    window.dispatchEvent(new HashChangeEvent('hashchange'));
  } else {
    window.location.hash = target;
  }
}

export function notePath(sid: string): string {
  return `/notes/${encodeURIComponent(sid)}`;
}

export function historyPath(sid: string): string {
  return `/history/${encodeURIComponent(sid)}`;
}
