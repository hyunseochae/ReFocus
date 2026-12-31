/**
 * E2E — boundaries that the reference scenario does not cover:
 *  1. A release build exposes no simulation path at all (T-36).
 *  2. A backend that dies mid-session is reported as an error, restarted, and comes back
 *     with the session marked interrupted and every device off — never auto-resumed (T-06, T-35).
 *     The part of the session's recording written before it died is kept and marked as cut short (DEC-048).
 */
import { _electron as electron, expect, test, type ElectronApplication, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import type { NoteDetail, SessionListItem, Snapshot } from '../src/shared/contract';

const APP_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

const state = (p: Page) => p.evaluate(() => window.refocus.invoke('state.get')) as Promise<Snapshot>;

async function waitFor<T>(what: string, read: () => Promise<T>, ok: (v: T) => boolean, timeoutMs: number): Promise<T> {
  const deadline = Date.now() + timeoutMs;
  let last: T | undefined;
  while (Date.now() < deadline) {
    try {
      last = await read();
      if (ok(last)) return last;
    } catch {
      /* backend restarting */
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`timed out waiting for ${what}: ${JSON.stringify(last)?.slice(0, 300)}`);
}

/** python.exe processes started (directly or indirectly) by this Electron instance — not by any other running copy of the app. */
function pythonDescendants(rootPid: number): number[] {
  const out = execFileSync(
    'powershell',
    ['-NoProfile', '-Command', 'Get-CimInstance Win32_Process | ForEach-Object { "$($_.ProcessId),$($_.ParentProcessId),$($_.Name)" }'],
    { encoding: 'utf8' },
  );
  const rows = out
    .split(/\r?\n/)
    .map((line) => line.trim().split(','))
    .filter((p) => p.length >= 3)
    .map(([pid, ppid, name]) => ({ pid: Number(pid), ppid: Number(ppid), name: name! }));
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
  return rows.filter((r) => family.has(r.pid) && r.name.toLowerCase() === 'python.exe').map((r) => r.pid);
}

function alive(pids: number[]): number[] {
  return pids.filter((pid) => {
    try {
      process.kill(pid, 0);
      return true;
    } catch {
      return false;
    }
  });
}

async function launch(env: Record<string, string>): Promise<{ app: ElectronApplication; page: Page; userData: string }> {
  const userData = fs.mkdtempSync(path.join(os.tmpdir(), 'refocus-e2e-'));
  const base = { ...process.env } as Record<string, string>;
  delete base.REFOCUS_BUILD;
  // REFOCUS_LCD=off: an automated run never opens the expression LCD's serial port (DEC-046).
  const app = await electron.launch({ args: ['.'], cwd: APP_DIR, env: { ...base, REFOCUS_USER_DATA: userData, REFOCUS_LCD: 'off', ...env } });
  const page = await app.firstWindow();
  await page.waitForLoadState('domcontentloaded');
  await waitFor('backend', () => state(page), (s) => s !== null, 60_000);
  return { app, page, userData };
}

test('a release build has no simulation path', async () => {
  const { app, page } = await launch({});
  const children = pythonDescendants(app.process().pid!);
  try {
    const snap = await state(page);
    expect(snap.build).toBe('release');
    const rejected = await page.evaluate(async () => {
      const call = (name: 'dev.status' | 'dev.configure' | 'dev.scenario', payload?: unknown) =>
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
    // The device screen shows no simulation controls.
    await page.getByRole('button', { name: '처음 설정 시작' }).click();
    await expect(page.getByRole('button', { name: '시험 알림 보내기' })).toBeVisible();
    expect(await page.getByRole('switch', { name: /가상 카메라/ }).count()).toBe(0);
    expect(await page.getByText('시뮬레이션 통과는 실물 시험 증거가 아닙니다').count()).toBe(0);
    // Nothing was captured just by opening the app.
    expect(snap.devices.camera.state).toBe('off');
    expect(snap.devices.mic.state).toBe('off');
  } finally {
    await app.close().catch(() => undefined);
  }
  expect(children.length).toBeGreaterThan(0);
  await waitFor('backend exit', async () => alive(children), (l) => l.length === 0, 15_000);
});

test('backend loss is shown as an error and recovered without resuming capture', async () => {
  const { app, page } = await launch({ REFOCUS_BUILD: 'dev', REFOCUS_SECRET_STORE: 'memory' });
  let restarted: number[] = [];
  try {
    await page.evaluate(() => window.refocus.invoke('dev.configure', { sim_camera: true, sim_mic: true }));
    await page.evaluate(() => window.refocus.invoke('calibration.prepare'));
    await page.evaluate(() => window.refocus.invoke('calibration.start'));
    await waitFor('baseline', () => state(page), (s) => s.calibration.has_baseline, 30_000);
    await page.evaluate(() => window.refocus.invoke('onboarding.complete'));
    const running = (await page.evaluate(() => window.refocus.invoke('session.start', { recording: 'permitted', external_summary: false }))) as Snapshot;
    expect(running.phase).toBe('MONITORING');
    const sid = running.session!.sid;
    await page.waitForTimeout(6_000); // let the session persist its liveness mark

    await page.evaluate(() => {
      const w = window as unknown as { __alive: boolean[] };
      w.__alive = [];
      window.refocus.on('backend', (b) => w.__alive.push(b.alive));
    });
    const pid = await app.evaluate(() => (globalThis as unknown as { __refocusBackendPid: () => number | null }).__refocusBackendPid());
    expect(pid).not.toBeNull();
    execFileSync('taskkill', ['/pid', String(pid), '/T', '/F']);

    // While the backend is gone the tray must not claim that capture is running.
    const down = await waitFor(
      'tray error',
      () => app.evaluate(() => (globalThis as unknown as { __refocusTray: { model: { state: string; status: string; canPause: boolean } } }).__refocusTray.model),
      (m) => m.state === 'error',
      10_000,
    );
    expect(down.status).toContain('백엔드 응답 없음');
    expect(down.canPause).toBe(false);

    const back = await waitFor('recovered backend', () => state(page), (s) => s.phase === 'IDLE' && s.notice?.code === 'recovered_from_crash', 60_000);
    expect(back.session).toBeNull();
    expect(back.devices.camera.state).toBe('off'); // no automatic resume
    expect(back.devices.mic.state).toBe('off');
    expect(back.errors.map((e) => e.code)).toContain('crash_recovered');
    // The restarted backend answers requests a moment before its event stream is back, so
    // "alive again" is waited for, not read once.
    const alive = await waitFor(
      'backend alive event',
      () => page.evaluate(() => (window as unknown as { __alive: boolean[] }).__alive),
      (seen) => seen.length > 1 && seen[seen.length - 1] === true,
      15_000,
    );
    expect(alive[0]).toBe(false);
    const sessions = (await page.evaluate(() => window.refocus.invoke('history.list'))) as SessionListItem[];
    const lost = sessions.find((s) => s.sid === sid)!;
    expect(lost.status).toBe('interrupted');
    expect(lost.active_ms).toBeGreaterThan(3_000);
    // What had been recorded when the backend died is kept, sealed and marked as cut short (DEC-048, FR-35).
    const note = (await page.evaluate((id) => window.refocus.invoke('notes.get', { sid: id }), sid)) as NoteDetail;
    expect(note.clip?.partial).toBe(true);
    expect(note.clip?.duration_ms ?? 0).toBeGreaterThan(1_000);
    const trayBack = await app.evaluate(() => (globalThis as unknown as { __refocusTray: { model: { state: string } } }).__refocusTray.model);
    expect(trayBack.state).toBe('idle');

    // The crash report is counted in the sidebar until it has been read on 오류·연결, and no
    // longer: nothing is left to put right (DEC-057). It stays readable on that visit.
    const listed = (await state(page)).errors.length;
    await expect(page.getByLabel(`해결할 문제 ${listed}건`)).toBeVisible();
    await page.locator('.sidebar a[href="#/errors"]').click();
    const read = await waitFor('crash report read', () => state(page), (s) => !s.errors.some((e) => e.code === 'crash_recovered'), 10_000);
    expect(read.notice?.code).not.toBe('recovered_from_crash');
    await expect(page.getByText('지난번에 앱이 비정상 종료되었습니다')).toBeVisible();
    await expect(page.getByText('확인함')).toBeVisible();
    if (read.errors.length === 0) await expect(page.locator('.sidebar').getByText('문제 없음')).toBeVisible();
    else await expect(page.getByLabel(`해결할 문제 ${read.errors.length}건`)).toBeVisible();
    await page.locator('.sidebar a[href="#/"]').first().click();
    await expect(page.getByText('지난번에 앱이 비정상 종료되었습니다')).toHaveCount(0); // the dashboard notice went with it
    await page.locator('.sidebar a[href="#/errors"]').click();
    await expect(page.getByText('지난번에 앱이 비정상 종료되었습니다')).toHaveCount(0); // gone on the next visit
    expect((await state(page)).errors.map((e) => e.code)).not.toContain('crash_recovered');
  } finally {
    restarted = pythonDescendants(app.process().pid!);
    await app.evaluate(() => (globalThis as unknown as { __refocusQuit: () => void }).__refocusQuit()).catch(() => undefined);
    await app.close().catch(() => undefined);
  }
  expect(restarted.length).toBeGreaterThan(0);
  await waitFor('backend exit', async () => alive(restarted), (l) => l.length === 0, 15_000);
});
