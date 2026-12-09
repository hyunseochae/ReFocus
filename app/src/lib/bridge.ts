import type { Bridge, BridgeError, CommandName, Commands, Snapshot } from '../shared/contract';

export type PayloadArgs<K extends CommandName> = Commands[K][0] extends void ? [] : [Commands[K][0]];

export function hasBridge(): boolean {
  return typeof window !== 'undefined' && typeof window.refocus === 'object' && window.refocus !== null;
}

export function getBridge(): Bridge {
  return window.refocus;
}

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null;
}

/**
 * Normalises whatever a rejected `invoke` produced into a BridgeError.
 * Preferred shape: the preload rejects with a plain `{ status, code, message? }`.
 * Fallback: Electron wraps handler errors into `Error("Error invoking remote method …: <text>")`,
 * so a JSON BridgeError embedded in the message is also recognised.
 */
export function toBridgeError(e: unknown): BridgeError {
  if (isRecord(e) && typeof e.code === 'string') {
    return {
      status: typeof e.status === 'number' ? e.status : 0,
      code: e.code,
      message: typeof e.message === 'string' ? e.message : undefined,
    };
  }
  const text = e instanceof Error ? e.message : typeof e === 'string' ? e : '';
  const start = text.indexOf('{');
  const end = text.lastIndexOf('}');
  if (start !== -1 && end > start) {
    try {
      const parsed: unknown = JSON.parse(text.slice(start, end + 1));
      if (isRecord(parsed) && typeof parsed.code === 'string') {
        return {
          status: typeof parsed.status === 'number' ? parsed.status : 0,
          code: parsed.code,
          message: typeof parsed.message === 'string' ? parsed.message : undefined,
        };
      }
    } catch {
      // not JSON — fall through
    }
  }
  return { status: 0, code: 'bridge_error', message: text || undefined };
}

export async function call<K extends CommandName>(name: K, ...payload: PayloadArgs<K>): Promise<Commands[K][1]> {
  try {
    return await getBridge().invoke(name, ...payload);
  } catch (e) {
    throw toBridgeError(e);
  }
}

export function isSnapshot(v: unknown): v is Snapshot {
  return isRecord(v) && typeof v.seq === 'number' && typeof v.phase === 'string' && isRecord(v.devices);
}

export function newCommandId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  return `cmd-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}
