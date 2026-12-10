/**
 * E2E — reference scenario (PRD 11 기준 시나리오) on a dev build with simulated inputs:
 * setup → calibration → start → hide to tray → drowsiness confirmed → mobile request →
 * PC alert → awake confirmation → local transcription + stubbed summary → evidence playback →
 * delete → quit.
 *
 * Runs in an isolated profile (own DB, in-memory key store). It produces NO real-device
 * evidence: push is answered by a local stub and the camera is synthetic (FR-36).
 */
import { _electron as electron, expect, test, type ElectronApplication, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import type { NoteDetail, Snapshot } from '../src/shared/contract';

const APP_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const SHOTS = process.env.REFOCUS_E2E_SHOTS;

let app: ElectronApplication;
let page: Page;
let userData: string;

const state = (p: Page) => p.evaluate(() => window.refocus.invoke('state.get')) as Promise<Snapshot>;

async function waitFor<T>(what: string, read: () => Promise<T>, ok: (v: T) => boolean, timeoutMs: number): Promise<T> {
  const deadline = Date.now() + timeoutMs;
  let last: T | undefined;
  while (Date.now() < deadline) {
    last = await read();
    if (ok(last)) return last;
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`timed out waiting for ${what}: ${JSON.stringify(last)?.slice(0, 400)}`);
}

async function shot(p: Page, name: string): Promise<void> {
  if (SHOTS) await p.screenshot({ path: path.join(SHOTS, `${name}.png`) });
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

test.beforeAll(async () => {
  userData = fs.mkdtempSync(path.join(os.tmpdir(), 'refocus-e2e-'));
  app = await electron.launch({
    args: ['.'],
    cwd: APP_DIR,
    env: { ...process.env, REFOCUS_BUILD: 'dev', REFOCUS_USER_DATA: userData, REFOCUS_SECRET_STORE: 'memory' } as Record<string, string>,
  });
  page = await app.firstWindow();
  await page.waitForLoadState('domcontentloaded');
});

test.afterAll(async () => {
  await app?.close().catch(() => undefined);
});

test('reference scenario: detect → alert → confirm → recover → evidence playback → delete → quit', async () => {
  // ------------------------------------------------------------------ boundary checks
  const first = await waitFor('backend', () => state(page).catch(() => null), (s) => s !== null, 60_000);
  expect(first!.build).toBe('dev');
  expect(first!.phase).toBe('IDLE');
  expect(first!.setup.onboarded).toBe(false);
  const surface = await page.evaluate(() => ({
    node: typeof (window as unknown as { require?: unknown }).require,
    proc: typeof (window as unknown as { process?: unknown }).process,
    keys: Object.keys(window.refocus).sort(),
  }));
  expect(surface).toEqual({ node: 'undefined', proc: 'undefined', keys: ['invoke', 'on', 'role'] });
  // Arbitrary commands, URLs and paths are refused by the bridge.
  const refused = await page.evaluate(async () => {
    const tryCall = (name: string, payload?: unknown) =>
      (window.refocus.invoke as (n: string, p?: unknown) => Promise<unknown>)(name, payload).then(
        () => 'ok',
        (e: { code: string }) => e.code,
      );
    return [
      await tryCall('shell.exec', { cmd: 'calc' }),
      await tryCall('notes.get', { eid: '../../secrets' }),
      await tryCall('notes.get', { eid: 'http://example.com/x' }),
    ];
  });
  expect(refused).toEqual(['bad_request', 'bad_request', 'bad_request']);

  // ------------------------------------------------------------------ S01 → S02
  await expect(page.getByRole('button', { name: '처음 설정 시작' })).toBeVisible();
  await shot(page, '01-onboarding');
  await page.getByRole('button', { name: '처음 설정 시작' }).click();
  await expect(page.getByRole('switch', { name: /가상 카메라/ })).toBeVisible();
  await page.getByRole('switch', { name: /가상 카메라/ }).click();
  await expect(page.getByRole('switch', { name: /가상 카메라/ })).toHaveAttribute('aria-checked', 'true');
  await page.getByRole('switch', { name: /가상 마이크/ }).click();
  await expect(page.getByRole('switch', { name: /가상 마이크/ })).toHaveAttribute('aria-checked', 'true');
  await expect(page.getByRole('switch', { name: /외부 API 대역/ })).toHaveAttribute('aria-checked', 'true'); // network blocked by default
  await page.getByRole('button', { name: '시험 알림 보내기' }).click();
  await waitFor('push request result', () => state(page), (s) => s.setup.mobile_check === 'request_ok', 10_000);
  await shot(page, '02-device-setup');

  // ------------------------------------------------------------------ S03 calibration
  await page.getByRole('button', { name: /다음: 개인 보정/ }).click();
  const begin = page.getByRole('button', { name: /측정 시작/ });
  await expect(begin).toBeEnabled();
  expect((await state(page)).devices.camera.state).toBe('on');
  await shot(page, '03-calibration-position');
  // The calibration preview: landmark points arrive (with the camera image for display, DEC-008).
  const previews = await page.evaluate(
    () =>
      new Promise<number>((resolve) => {
        let n = 0;
        const off = window.refocus.on('preview', (f) => {
          if (f.valid && f.points.length > 0) n += 1;
        });
        setTimeout(() => {
          off();
          resolve(n);
        }, 1500);
      }),
  );
  expect(previews).toBeGreaterThan(5);
  await shot(page, '03-calibration-preview');
  await begin.click();
  await expect(page.getByText('1/2 · 화면 보기')).toBeVisible();
  await expect(page.getByText('개인 기준을 저장했습니다')).toBeVisible({ timeout: 30_000 });
  const calibrated = await state(page);
  expect(calibrated.calibration.has_baseline).toBe(true);
  expect(calibrated.calibration.last_result?.valid_ratio).toBeGreaterThanOrEqual(0.8);
  expect(calibrated.devices.camera.state).toBe('off'); // released after measuring
  await shot(page, '03-calibration-done');
  await page.getByRole('button', { name: /설정 마치고 대시보드로/ }).click();

  // ------------------------------------------------------------------ S04 → S05
  await expect(page.getByRole('heading', { name: '학습 시작 준비' })).toBeVisible();
  await page.getByRole('radio', { name: /허가받았어요/ }).check({ force: true });
  await page.getByRole('switch', { name: /전사 텍스트를 외부 서비스로 보내 요약 받기/ }).click();
  await shot(page, '04-dashboard-ready');
  const start = page.getByRole('button', { name: '학습 시작', exact: true });
  await start.dblclick(); // a double click must still open exactly one session (FR-01)
  const running = await waitFor('session', () => state(page), (s) => s.phase === 'MONITORING', 15_000);
  const sid = running.session!.sid;
  expect(running.session!.recording).toBe('permitted');
  expect(running.session!.external_summary).toBe(true);
  expect(running.devices.camera.state).toBe('on');
  expect(running.devices.mic.state).toBe('on');
  const sessions = (await page.evaluate(() => window.refocus.invoke('history.list'))) as { sid: string }[];
  expect(sessions.map((s) => s.sid)).toEqual([sid]);
  await page.waitForTimeout(1200);
  await shot(page, '05-dashboard-running');

  // ------------------------------------------------------------------ S06 background
  await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0]!.close());
  await waitFor('window hidden', () => app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0]!.isVisible()), (v) => v === false, 5_000);
  const before = await state(page);
  await page.waitForTimeout(4_500);
  const after = await state(page);
  expect(after.phase).toBe('MONITORING');
  expect(after.session!.active_ms - before.session!.active_ms).toBeGreaterThan(3_500); // still collecting while hidden
  expect(after.devices.camera.state).toBe('on');
  const tray = await app.evaluate(() => (globalThis as unknown as { __refocusTray: { model: Record<string, unknown> } }).__refocusTray.model);
  expect(tray.state).toBe('monitoring');
  expect(tray.camera).toBe('카메라: 사용 중');
  expect(String(tray.mic)).toContain('마이크: 사용 중');
  expect(tray.canPause).toBe(true);
  expect(tray.canResume).toBe(false);

  // ------------------------------------------------------------------ looking down is not drowsiness
  await page.evaluate(() => window.refocus.invoke('dev.scenario', { scenario: 'looking_down' }));
  const held = await waitFor('held judgement', () => state(page), (s) => s.detection.hold === 'looking_down', 5_000);
  expect(held.detection.level).toBe('normal');
  await page.waitForTimeout(4_000); // twice the 2 s that visible closed eyes would need
  const stillHeld = await state(page);
  expect(stillHeld.phase).toBe('MONITORING');
  expect(stillHeld.event).toBeNull();
  expect(stillHeld.detection.hold).toBe('looking_down');
  await page.evaluate(() => window.refocus.invoke('dev.scenario', { scenario: 'awake' }));
  await waitFor('judgement resumed', () => state(page), (s) => s.detection.hold === null, 5_000);

  // ------------------------------------------------------------------ drowsiness → alerts
  await page.evaluate(() => window.refocus.invoke('dev.scenario', { scenario: 'eyes_closed' }));
  const alerting = await waitFor('confirmation', () => state(page), (s) => s.phase === 'ALERTING', 8_000);
  const eid = alerting.event!.eid;
  expect(alerting.event!.reason).toBe('eye_closure');
  expect(['requested', 'scheduled']).toContain(alerting.event!.stages.mobile_1);
  expect(alerting.event!.pc_alert).toBe(false);
  expect(await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().length)).toBe(1); // no overlay yet

  const overlayPromise = app.waitForEvent('window', { timeout: 40_000 });
  const escalated = await waitFor('pc alert', () => state(page), (s) => s.event?.pc_alert === true, 30_000);
  const flaggedAt = Date.now();
  expect(escalated.event!.elapsed_ms).toBeGreaterThanOrEqual(20_000);
  expect(escalated.event!.elapsed_ms).toBeLessThan(21_500);
  expect(escalated.event!.stages.mobile_2).toBe('requested');
  expect(escalated.event!.stages.pc).toBe('shown');
  const overlay = await overlayPromise;
  await expect(overlay.getByText('수업으로 돌아올 시간이에요')).toBeVisible();
  expect(Date.now() - flaggedAt).toBeLessThan(3_000);
  const overlayInfo = await app.evaluate(({ BrowserWindow, screen }) => {
    const win = BrowserWindow.getAllWindows().find((w) => w.isAlwaysOnTop())!;
    const b = win.getBounds();
    const d = screen.getDisplayMatching(b).bounds;
    return { onTop: win.isAlwaysOnTop(), covers: b.width >= d.width && b.height >= d.height, visible: win.isVisible(), mainVisible: BrowserWindow.getAllWindows().some((w) => !w.isAlwaysOnTop() && w.isVisible()), bounds: `${b.x},${b.y} ${b.width}x${b.height}`, display: `${d.x},${d.y} ${d.width}x${d.height}` };
  });
  expect(overlayInfo, `${overlayInfo.bounds} vs ${overlayInfo.display}`).toMatchObject({ onTop: true, covers: true, visible: true, mainVisible: false });
  expect(await overlay.evaluate(() => window.refocus.role)).toBe('overlay');
  const animated = await overlay.evaluate(() => document.getAnimations().filter((a) => a.playState === 'running').length);
  expect(animated).toBe(0); // static: no blinking (FR-19)
  expect(await overlay.locator('audio, video').count()).toBe(0); // and no forced sound
  await shot(overlay, '09-overlay');

  // ------------------------------------------------------------------ awake confirmation (keyboard)
  await page.evaluate(() => window.refocus.invoke('dev.scenario', { scenario: 'awake' }));
  // Keyboard choices are armed 0.8 s after the alert appears (unit-tested); wait past that.
  await overlay.waitForTimeout(1_000);
  const closed = overlay.waitForEvent('close');
  await overlay.keyboard.press('Enter').catch(() => undefined);
  await waitFor('event closed', () => state(page), (s) => s.event === null && s.phase === 'MONITORING', 6_000);
  await closed;
  expect(await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().length)).toBe(1);

  // ------------------------------------------------------------------ recovery (no focus steal)
  const done = await waitFor('note', () => state(page), (s) => s.unseen_notes === 1 || s.jobs.some((j) => j.phase === 'FAILED'), 120_000);
  expect(done.jobs.filter((j) => j.phase === 'FAILED')).toEqual([]);
  expect(done.phase).toBe('MONITORING'); // detection kept running during transcription
  expect(await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0]!.isVisible())).toBe(false);
  const trayAfter = await app.evaluate(() => (globalThis as unknown as { __refocusTray: { model: { unseen: number } } }).__refocusTray.model);
  expect(trayAfter.unseen).toBe(1);

  const history = (await page.evaluate((s) => window.refocus.invoke('history.get', { sid: s }), sid)) as {
    events: { eid: string; reaction: string | null; awake_ms: number | null; alerts: { stage: string; provider_status: string }[]; has_note: boolean }[];
  };
  expect(history.events).toHaveLength(1);
  expect(history.events[0]!.eid).toBe(eid);
  expect(history.events[0]!.reaction).toBe('direct');
  expect(history.events[0]!.awake_ms).toBeGreaterThan(20_000);
  expect(history.events[0]!.alerts.map((a) => `${a.stage}:${a.provider_status}`)).toEqual(['mobile_1:200', 'mobile_2:200', 'pc:shown']);
  expect(history.events[0]!.has_note).toBe(true);

  // ------------------------------------------------------------------ S11 / S12 evidence + audio
  await app.evaluate(() => (globalThis as unknown as { __refocusTray: { click(id: string): void } }).__refocusTray.click('notes'));
  await waitFor('window shown', () => app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0]!.isVisible()), (v) => v === true, 5_000);
  await expect(page).toHaveURL(/#\/notes/);
  await shot(page, '11-notes-list');
  const detail = (await page.evaluate((e) => window.refocus.invoke('notes.get', { eid: e }), eid)) as NoteDetail;
  expect(detail.variant).toBe('full');
  expect(detail.clip!.partial).toBe(false);
  expect(detail.clip!.audio_url).toMatch(/^refocus-media:\/\/clip\/[0-9a-f]+$/);
  expect(detail.clip!.gaps).toEqual([]);
  expect(detail.segments.length).toBeGreaterThan(0);
  expect(detail.note!.summary.length).toBeGreaterThan(0);
  const ids = new Set(detail.segments.map((s) => s.seg_id));
  for (const item of [detail.note!.topic, ...detail.note!.summary, ...detail.note!.concepts, ...detail.note!.examples]) {
    expect(item.evidence.length).toBeGreaterThan(0);
    for (const id of item.evidence) expect(ids.has(id)).toBe(true);
  }
  // The event audio covers the session up to the confirmation, never more than buffer + 60 s.
  expect(detail.clip!.duration_ms).toBeGreaterThan(25_000);
  expect(detail.clip!.duration_ms).toBeLessThan(660_000);
  expect(detail.clip!.detected_at_ms).toBeLessThan(detail.clip!.duration_ms);

  await page.goto(page.url().replace(/#.*$/, `#/notes/${eid}`));
  const chip = page.getByRole('button', { name: /근거 구간 .*로 이동해 원음 재생/ }).last();
  await expect(chip).toBeVisible();
  await shot(page, '12-note-detail');
  // T-29: for up to five evidence positions, the place shown and the place where playback
  // actually starts differ by at most 0.5 s. Measured on the <audio> element's own `seeked`.
  const buttons = page.locator('.segment__btn');
  const count = Math.min(5, await buttons.count());
  expect(count).toBe(Math.min(5, detail.segments.length));
  const order = [count - 1, 0, ...Array.from({ length: count }, (_, i) => i).slice(1, count - 1)];
  const errors: number[] = [];
  for (const i of order) {
    const expected = detail.segments[i]!.t0;
    const seeked = page.evaluate(
      () =>
        new Promise<{ t: number; error: number | null }>((resolve) => {
          const a = document.querySelector('audio')!;
          const done = () => resolve({ t: a.currentTime, error: a.error?.code ?? null });
          a.addEventListener('seeked', done, { once: true });
          a.addEventListener('error', done, { once: true });
          setTimeout(done, 10_000);
        }),
    );
    await buttons.nth(i).click();
    const at = await seeked;
    expect(at.error).toBeNull();
    errors.push(Math.abs(at.t * 1000 - expected));
    await expect(buttons.nth(i)).toHaveAttribute('aria-current', 'true');
  }
  expect(Math.max(...errors), `seek errors (ms): ${errors.join(', ')}`).toBeLessThanOrEqual(500);
  const audio = await waitFor(
    'audio playing',
    () =>
      page.evaluate(() => {
        const a = document.querySelector('audio')!;
        return { paused: a.paused, duration: a.duration, ready: a.readyState, error: a.error?.code ?? null };
      }),
    (a) => a.error !== null || (a.ready >= 2 && !a.paused),
    15_000,
  );
  expect(audio.error).toBeNull();
  expect(Math.abs(audio.duration * 1000 - detail.clip!.duration_ms)).toBeLessThan(200);
  await page.evaluate(() => document.querySelector('audio')!.pause());
  await shot(page, '12-note-evidence-playing');

  // ------------------------------------------------------------------ delete
  const clipsDir = path.join(userData, 'data', 'clips');
  expect(fs.readdirSync(clipsDir).filter((f) => f.endsWith('.wav'))).toHaveLength(1);
  await page.getByRole('button', { name: '삭제', exact: true }).click();
  await page.getByRole('button', { name: '이 이벤트 자료 삭제' }).click();
  await waitFor('note removed', () => page.evaluate(() => window.refocus.invoke('notes.list')) as Promise<unknown[]>, (l) => l.length === 0, 10_000);
  await waitFor('file removed', async () => fs.readdirSync(clipsDir), (files) => files.length === 0, 15_000);
  const gone = await page.evaluate((e) => window.refocus.invoke('notes.get', { eid: e }).then(() => 'ok', (err: { status: number }) => err.status), eid);
  expect(gone).toBe(404);

  // ------------------------------------------------------------------ tray pause / resume / stop
  await app.evaluate(() => (globalThis as unknown as { __refocusTray: { click(id: string): void } }).__refocusTray.click('pause'));
  const paused = await waitFor('paused', () => state(page), (s) => s.phase === 'PAUSED', 8_000);
  expect(paused.session!.sid).toBe(sid); // T-06: the tray command acted on the same session the dashboard shows
  expect(paused.devices.camera.state).toBe('off');
  expect(paused.devices.mic.state).toBe('off');
  const trayPaused = await app.evaluate(() => (globalThis as unknown as { __refocusTray: { model: Record<string, unknown> } }).__refocusTray.model);
  expect(trayPaused).toMatchObject({ state: 'paused', camera: '카메라: 꺼짐', canPause: false, canResume: true, canStop: true });
  const frozen = paused.session!.active_ms;
  await page.waitForTimeout(2_500);
  expect((await state(page)).session!.active_ms).toBe(frozen);
  await app.evaluate(() => (globalThis as unknown as { __refocusTray: { click(id: string): void } }).__refocusTray.click('resume'));
  await waitFor('resumed', () => state(page), (s) => s.phase === 'MONITORING' && s.devices.camera.state === 'on', 8_000);
  await page.goto(page.url().replace(/#.*$/, '#/'));
  await page.getByRole('button', { name: '세션 종료' }).click();
  const confirmStop = page.getByRole('alertdialog').getByRole('button', { name: /종료/ });
  if (await confirmStop.count()) await confirmStop.first().click();
  const idle = await waitFor('stopped', () => state(page), (s) => s.phase === 'IDLE', 8_000);
  expect(idle.session).toBeNull();
  expect(idle.devices.camera.state).toBe('off');
  expect(idle.devices.mic.state).toBe('off');
  // T-04: the finished session can be looked up again, with the pause excluded from its active time.
  const finished = (await page.evaluate((s) => window.refocus.invoke('history.get', { sid: s }), sid)) as {
    status: string; ended_utc: string | null; active_ms: number; intervals: { duration_ms: number }[]; events: { eid: string }[];
  };
  expect(finished.status).toBe('stopped');
  expect(finished.ended_utc).not.toBeNull();
  expect(finished.intervals).toHaveLength(2);
  expect(finished.active_ms).toBe(finished.intervals.reduce((sum, i) => sum + i.duration_ms, 0));
  expect(finished.events.map((ev) => ev.eid)).toEqual([eid]);
  await page.goto(page.url().replace(/#.*$/, '#/history'));
  await page.waitForTimeout(600);
  await shot(page, '13-history');

  // ------------------------------------------------------------------ quit: no orphan processes
  const children = pythonDescendants(app.process().pid!);
  expect(children.length).toBeGreaterThan(0); // backend (+ STT worker)
  const exited = app.waitForEvent('close', { timeout: 20_000 });
  await app.evaluate(() => (globalThis as unknown as { __refocusQuit: () => void }).__refocusQuit()).catch(() => undefined);
  await exited;
  await waitFor('backend exit', async () => alive(children), (list) => list.length === 0, 10_000);
  // Nothing sensitive in the general log (FR-32).
  const log = fs.readFileSync(path.join(userData, 'data', 'logs', 'backend.log'), 'utf8');
  for (const s of detail.segments) expect(log).not.toContain(s.text);
});
