/**
 * E2E — detection check window (DEC-043) on a dev build with a simulated camera.
 *
 * Covers the main-process wiring that unit tests cannot reach: a second, separate window
 * with the restricted bridge (role 'check'), the camera image and landmark stream arriving in it, a dry run
 * that records and sends nothing, a session taking the camera over, and the camera being
 * released when the window is closed.
 *
 * Runs in an isolated profile. It produces NO real-device evidence (FR-36): whether the
 * detector reads a real face correctly is what a person checks in this window.
 */
import { _electron as electron, expect, test, type ElectronApplication, type Page } from '@playwright/test';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import type { SessionListItem, Snapshot } from '../src/shared/contract';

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

/** The check window scrolls inside its root, so a tall capture is taken in viewport-sized steps. */
async function shot(p: Page, name: string): Promise<void> {
  if (!SHOTS) return;
  const steps = await p.evaluate(() => {
    const root = document.querySelector('.checkwin');
    return root ? Math.ceil(root.scrollHeight / root.clientHeight) : 1;
  });
  for (let i = 0; i < steps; i += 1) {
    await p.evaluate((n) => {
      const root = document.querySelector('.checkwin');
      root?.scrollTo(0, n * root.clientHeight);
    }, i);
    await p.screenshot({ path: path.join(SHOTS, `${name}-${i + 1}.png`) });
  }
  await p.evaluate(() => document.querySelector('.checkwin')?.scrollTo(0, 0));
}

const scenario = (name: string) => page.evaluate((s) => window.refocus.invoke('dev.scenario', { scenario: s as never }), name);
const windowCount = () => app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().length);

test.beforeAll(async () => {
  userData = fs.mkdtempSync(path.join(os.tmpdir(), 'refocus-e2e-'));
  app = await electron.launch({
    args: ['.'],
    cwd: APP_DIR,
    // REFOCUS_LCD=off: an automated run never opens the expression LCD's serial port (DEC-046).
    env: { ...process.env, REFOCUS_BUILD: 'dev', REFOCUS_USER_DATA: userData, REFOCUS_SECRET_STORE: 'memory', REFOCUS_LCD: 'off' } as Record<string, string>,
  });
  page = await app.firstWindow();
  await page.waitForLoadState('domcontentloaded');
});

test.afterAll(async () => {
  await app?.close().catch(() => undefined);
  if (userData) fs.rmSync(userData, { recursive: true, force: true, maxRetries: 5 });
});

test('detection check: separate window, dry run records nothing, a session takes over, closing releases the camera', async () => {
  // ------------------------------------------------------------------ setup with simulated inputs
  await waitFor('backend', () => state(page).catch(() => null), (s) => s !== null, 60_000);
  await page.getByRole('button', { name: '처음 설정 시작' }).click();
  await page.getByRole('switch', { name: /가상 카메라/ }).click();
  await expect(page.getByRole('switch', { name: /가상 카메라/ })).toHaveAttribute('aria-checked', 'true');
  await page.getByRole('switch', { name: /가상 마이크/ }).click();
  await expect(page.getByRole('switch', { name: /가상 마이크/ })).toHaveAttribute('aria-checked', 'true');
  await page.getByRole('button', { name: /다음: 개인 보정/ }).click();
  await expect(page.getByRole('button', { name: /측정 시작/ })).toBeEnabled();
  await page.getByRole('button', { name: /측정 시작/ }).click();
  await expect(page.getByText('개인 기준을 저장했습니다')).toBeVisible({ timeout: 30_000 });
  await page.getByRole('button', { name: /설정 마치고 대시보드로/ }).click();
  await expect(page.getByRole('heading', { name: '학습 시작 준비' })).toBeVisible();
  expect(await windowCount()).toBe(1);

  // ------------------------------------------------------------------ a separate window with the restricted bridge
  const [check] = await Promise.all([app.waitForEvent('window'), page.getByRole('button', { name: '감지 확인 창 열기' }).click()]);
  await check.waitForLoadState('domcontentloaded');
  expect(await windowCount()).toBe(2);
  const surface = await check.evaluate(() => ({
    role: window.refocus.role,
    node: typeof (window as unknown as { require?: unknown }).require,
    proc: typeof (window as unknown as { process?: unknown }).process,
    keys: Object.keys(window.refocus).sort(),
  }));
  expect(surface).toEqual({ role: 'check', node: 'undefined', proc: 'undefined', keys: ['invoke', 'on', 'role'] });
  await expect(check).toHaveTitle('ReFocus 감지 확인');

  // ------------------------------------------------------------------ dry run: camera only, no session
  const mode = check.locator('.checkwin__head .pill');
  const judgement = check.locator('.check-status .pill');
  await expect(mode).toHaveText('시험 모드 · 알림 없음');
  const dry = await waitFor('dry run', () => state(page), (s) => s.phase === 'CHECKING', 10_000);
  expect(dry.session).toBeNull();
  expect(dry.devices.camera.state).toBe('on');
  expect(dry.devices.mic.state).toBe('off');
  await expect(judgement).toHaveText('정상 · 눈 뜸', { timeout: 15_000 });
  const tray = await app.evaluate(() => (globalThis as unknown as { __refocusTray: { model: { status: string; camera: string } } }).__refocusTray.model);
  expect(tray.status).toContain('감지 확인 중');
  expect(tray.camera).toBe('카메라: 사용 중');
  // The camera image (here the simulated camera's drawing) and the landmark points arrive in this window…
  const countPreviews = (p: Page) =>
    p.evaluate(
      () =>
        new Promise<{ frames: number; withImage: number }>((resolve) => {
          const seen = { frames: 0, withImage: 0 };
          const off = window.refocus.on('preview', (f) => {
            if (f.points.length > 0) seen.frames += 1;
            if (typeof f.image === 'string' && f.image.startsWith('data:image/jpeg;base64,')) seen.withImage += 1;
          });
          setTimeout(() => {
            off();
            resolve(seen);
          }, 1500);
        }),
    );
  const [inCheck, inMain] = await Promise.all([countPreviews(check), countPreviews(page)]);
  expect(inCheck.frames).toBeGreaterThan(5);
  expect(inCheck.withImage).toBe(inCheck.frames);
  // …and only there: the main window is not showing a preview, so it gets none.
  expect(inMain).toEqual({ frames: 0, withImage: 0 });
  const image = check.locator('.landmark-image');
  await expect(image).toBeVisible();
  expect((await image.getAttribute('src'))?.startsWith('data:image/jpeg;base64,')).toBe(true);
  await shot(check, 'check-01-normal');

  // Head down with hidden eyes: judgement is held, not counted.
  await scenario('looking_down');
  await expect(judgement).toHaveText('아래를 보는 중', { timeout: 10_000 });
  await shot(check, 'check-02-looking-down');

  // Eyes closed: suspected after a moment, confirmed after a minute (DEC-054) — in the window, and nowhere else.
  await scenario('awake');
  await expect(judgement).toHaveText('정상 · 눈 뜸', { timeout: 10_000 });
  await scenario('eyes_closed');
  const entries = check.locator('.check-log__item');
  await expect(judgement).toHaveText('졸음 의심', { timeout: 10_000 });
  await check.waitForTimeout(4_000);
  await expect(entries).toHaveCount(0); // two seconds of it used to be enough
  await expect(entries).toHaveCount(1, { timeout: 75_000 });
  await expect(entries.first()).toContainText('눈 감김 지속');
  await expect(entries.first()).toContainText('시험 · 알림 없음');
  await shot(check, 'check-03-confirmed');
  const after = await state(page);
  expect(after.phase).toBe('CHECKING'); // never ALERTING
  expect(after.event).toBeNull();
  expect(await windowCount()).toBe(2); // no PC alert overlay
  expect(((await page.evaluate(() => window.refocus.invoke('history.list'))) as SessionListItem[]).length).toBe(0);
  await scenario('awake');

  // ------------------------------------------------------------------ a session takes the camera over; the window keeps watching
  await page.getByRole('button', { name: '학습 시작', exact: true }).click();
  const running = await waitFor('session', () => state(page), (s) => s.phase === 'MONITORING', 15_000);
  expect(running.devices.camera.state).toBe('on');
  await expect(mode).toHaveText('학습 세션 중 · 실제 판정', { timeout: 10_000 });
  await expect(judgement).toHaveText('정상 · 눈 뜸', { timeout: 15_000 });
  await shot(check, 'check-04-session');

  // Ending the session closes the camera; the window does not reopen it by itself.
  await page.evaluate(() => window.refocus.invoke('session.action', { action: 'stop' }));
  await waitFor('idle', () => state(page), (s) => s.phase === 'IDLE' && s.devices.camera.state === 'off', 10_000);
  await expect(mode).toHaveText('꺼짐');
  await new Promise((r) => setTimeout(r, 1500));
  expect((await state(page)).devices.camera.state).toBe('off');
  await check.getByRole('button', { name: '시험 시작' }).click();
  await waitFor('dry run again', () => state(page), (s) => s.phase === 'CHECKING', 10_000);

  // ------------------------------------------------------------------ closing the window releases the camera
  await check.close();
  await waitFor('released', () => state(page), (s) => s.phase === 'IDLE' && s.devices.camera.state === 'off', 10_000);
  expect(await windowCount()).toBe(1);

  // The tray opens it too.
  const [again] = await Promise.all([
    app.waitForEvent('window'),
    app.evaluate(() => (globalThis as unknown as { __refocusTray: { click(id: string): void } }).__refocusTray.click('check')),
  ]);
  await again.waitForLoadState('domcontentloaded');
  await waitFor('dry run from tray', () => state(page), (s) => s.phase === 'CHECKING', 10_000);
  await again.close();
  await waitFor('released again', () => state(page), (s) => s.phase === 'IDLE' && s.devices.camera.state === 'off', 10_000);
});
