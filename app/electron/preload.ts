/**
 * Restricted bridge (SPEC 9.2): the only surface the renderer has. No Node, no URLs,
 * no file paths — a closed command set and four read-only event channels.
 */
import { contextBridge, ipcRenderer } from 'electron';

const EVENTS = ['snapshot', 'preview', 'backend', 'navigate'] as const;
type EventName = (typeof EVENTS)[number];

const role: 'main' | 'overlay' | 'check' = process.argv.includes('--refocus-role=overlay')
  ? 'overlay'
  : process.argv.includes('--refocus-role=check')
    ? 'check'
    : 'main';

contextBridge.exposeInMainWorld('refocus', {
  role,
  async invoke(name: string, payload?: unknown): Promise<unknown> {
    const result = (await ipcRenderer.invoke('refocus:invoke', name, payload)) as
      | { ok: true; data: unknown }
      | { ok: false; error: { status: number; code: string; message?: string } };
    if (result.ok) return result.data;
    // A plain object survives the context bridge; the UI maps `code` to copy.
    return Promise.reject({ status: result.error.status, code: result.error.code, message: result.error.message });
  },
  on(event: EventName, listener: (payload: unknown) => void): () => void {
    if (!EVENTS.includes(event) || typeof listener !== 'function') return () => undefined;
    const handler = (_e: unknown, payload: unknown) => listener(payload);
    ipcRenderer.on(`refocus:${event}`, handler);
    return () => {
      ipcRenderer.removeListener(`refocus:${event}`, handler);
    };
  },
});
