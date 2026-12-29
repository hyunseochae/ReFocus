/**
 * Smoke test of the PACKAGED app (DEC-045) — the .exe the installer puts on a PC, not the
 * repository build. Run after `npm run dist` or `npm run dist:dir`:
 *
 *   npm run e2e:packaged
 *   REFOCUS_PACKAGED_EXE=<path to an installed ReFocus.exe> npm run e2e:packaged
 *
 * What it shows: the packaged shell starts the backend with the Python it ships, finds the
 * bundled models, is a release build with no simulation path, captures nothing on start, and
 * leaves no process behind on quit.
 *
 * What it does NOT show: a camera or microphone is never opened here, so real capture in the
 * installed app is not covered. It runs in an isolated profile and is no real-device evidence.
 */
import { _electron as electron, expect, test } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Snapshot } from '../src/shared/contract';

const APP_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const EXE = path.resolve(process.env.REFOCUS_PACKAGED_EXE ?? path.join(APP_DIR, 'release', 'win-unpacked', 'ReFocus.exe'));

async function waitFor<T>(what: string, read: () => Promise<T>, ok: (v: T) => boolean, timeoutMs: number): Promise<T> {
  const deadline = Date.now() + timeoutMs;
  let last: T | undefined;
  while (Date.now() < deadline) {
    try {
      last = await read();
      if (ok(last)) return last;
    } catch {
      /* backend still starting */
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`timed out waiting for ${what}: ${JSON.stringify(last)?.slice(0, 300)}`);
}

/** python.exe processes under this app instance, with the file each one runs from. */
function pythonDescendants(rootPid: number): { pid: number; exe: string }[] {
  const out = execFileSync(
    'powershell',
    ['-NoProfile', '-Command', 'Get-CimInstance Win32_Process | ForEach-Object { "$($_.ProcessId)|$($_.ParentProcessId)|$($_.Name)|$($_.ExecutablePath)" }'],
    { encoding: 'utf8' },
  );
  const rows = out
    .split(/\r?\n/)
    .map((line) => line.trim().split('|'))
    .filter((p) => p.length >= 4)
    .map(([pid, ppid, name, exe]) => ({ pid: Number(pid), ppid: Number(ppid), name: name!, exe: exe! }));
  const family = new Set<number>([rootPid]);
  for (let grew = true; grew; ) {
    grew = false;
    for (const r of rows) {
      if (family.has(r.ppid) && !family.has(r.pid)) {
        family.add(r.pid);
        grew = true;
      }
    }
  }
  return rows.filter((r) => family.has(r.pid) && r.name.toLowerCase() === 'python.exe');
}

const alive = (pids: number[]) =>
  pids.filter((pid) => {
    try {
      process.kill(pid, 0);
      return true;
    } catch {
      return false;
    }
  });

test('the packaged app runs on its own runtime and is a release build', async () => {
  expect(fs.existsSync(EXE), `${EXE} is missing - run "npm run dist:dir" first`).toBe(true);
  const resources = path.join(path.dirname(EXE), 'resources');
  const userData = fs.mkdtempSync(path.join(os.tmpdir(), 'refocus-e2e-'));
  const env = { ...process.env } as Record<string, string>;
  // Nothing from a developer shell may leak in: the packaged app must stand on its own.
  for (const key of Object.keys(env)) if (/^(REFOCUS_|PYTHON|VIRTUAL_ENV)/i.test(key)) delete env[key];

  const app = await electron.launch({ executablePath: EXE, args: [], cwd: os.tmpdir(), env: { ...env, REFOCUS_USER_DATA: userData, REFOCUS_START_HIDDEN: '1', REFOCUS_LCD: 'off' } });
  let backendPids: number[] = [];
  try {
    const page = await app.firstWindow();
    await page.waitForLoadState('domcontentloaded');
    const read = () => page.evaluate(() => window.refocus.invoke('state.get')) as Promise<Snapshot>;
    const snap = await waitFor('backend', read, (s) => s !== null, 90_000);

    expect(await app.evaluate(({ app: a }) => a.isPackaged)).toBe(true);
    expect(snap.build).toBe('release');
    expect(snap.phase).toBe('IDLE');
    // The bundled speech model was found; nothing is captured just by opening the app.
    expect(snap.setup.stt_model).toBe('ready');
    expect(snap.devices.camera.state).toBe('off');
    expect(snap.devices.mic.state).toBe('off');
    expect(snap.errors.map((e) => e.code)).toEqual([]);

    // The backend is the interpreter shipped inside the app, not one found on this PC.
    const backends = pythonDescendants(app.process().pid!);
    backendPids = backends.map((b) => b.pid);
    expect(backends.length).toBeGreaterThan(0);
    for (const b of backends) expect(b.exe.toLowerCase()).toBe(path.join(resources, 'python', 'python.exe').toLowerCase());

    // No simulation path (FR-36 / T-36): the module is not even shipped.
    expect(fs.existsSync(path.join(resources, 'backend', 'refocus', 'devtools.py'))).toBe(false);
    const rejected = await page.evaluate(async () => {
      const call = (name: string, payload?: unknown) =>
        (window.refocus.invoke as (n: string, p?: unknown) => Promise<unknown>)(name, payload).then(
          () => 'ok',
          (e: { code: string; status: number }) => `${e.status}:${e.code}`,
        );
      return [await call('dev.status'), await call('dev.configure', { sim_camera: true }), await call('dev.scenario', { scenario: 'eyes_closed' })];
    });
    expect(rejected).toEqual(['404:not_available', '404:not_available', '404:not_available']);
    const hooks = await app.evaluate(() => {
      const g = globalThis as Record<string, unknown>;
      return [typeof g.__refocusTray, typeof g.__refocusQuit, typeof g.__refocusBackendPid];
    });
    expect(hooks).toEqual(['undefined', 'undefined', 'undefined']);

    // The first screen renders from inside the package (fonts, styles, script).
    await expect(page.getByRole('button', { name: '처음 설정 시작' })).toBeVisible();

    // User data goes to the profile, never next to the program files.
    expect(fs.existsSync(path.join(userData, 'data', 'refocus.db'))).toBe(true);
  } finally {
    await app.close().catch(() => undefined);
  }
  await waitFor('backend exit', async () => alive(backendPids), (l) => l.length === 0, 20_000);
  fs.rmSync(userData, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 });
});
