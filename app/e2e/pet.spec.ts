/**
 * E2E — the pet screen (DEC-051): the expression LCD's eyes and orientation are chosen
 * from the main menu, and a choice made there reaches the backend's stored settings through
 * the real renderer → main (routes.ts) → local API path, and is still there after a restart.
 *
 * No display takes part: REFOCUS_LCD=off, so the serial port is never opened. What the board
 * draws is for a person to look at (TEST_PLAN L-10).
 */
import { _electron as electron, expect, test, type ElectronApplication, type Page } from '@playwright/test';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Settings, Snapshot } from '../src/shared/contract';

const APP_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const SHOTS = process.env.REFOCUS_E2E_SHOTS;

const state = (p: Page) => p.evaluate(() => window.refocus.invoke('state.get')) as Promise<Snapshot>;
const settings = (p: Page) => p.evaluate(() => window.refocus.invoke('settings.get')) as Promise<Settings>;

async function waitFor<T>(what: string, read: () => Promise<T>, ok: (v: T) => boolean, timeoutMs: number): Promise<T> {
  const deadline = Date.now() + timeoutMs;
  let last: T | undefined;
  while (Date.now() < deadline) {
    try {
      last = await read();
      if (ok(last)) return last;
    } catch {
      /* backend starting */
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`timed out waiting for ${what}: ${JSON.stringify(last)?.slice(0, 300)}`);
}

async function launch(userData: string): Promise<{ app: ElectronApplication; page: Page }> {
  const base = { ...process.env } as Record<string, string>;
  // REFOCUS_LCD=off: an automated run never opens the expression LCD's serial port (DEC-046).
  const env = { ...base, REFOCUS_USER_DATA: userData, REFOCUS_LCD: 'off', REFOCUS_BUILD: 'dev', REFOCUS_SECRET_STORE: 'memory' };
  const app = await electron.launch({ args: ['.'], cwd: APP_DIR, env });
  const page = await app.firstWindow();
  await page.waitForLoadState('domcontentloaded');
  await waitFor('backend', () => state(page), (s) => s !== null, 60_000);
  return { app, page };
}

async function quit(app: ElectronApplication): Promise<void> {
  await app.evaluate(() => (globalThis as unknown as { __refocusQuit: () => void }).__refocusQuit()).catch(() => undefined);
  await app.close().catch(() => undefined);
}

test('pet screen: the eyes and the orientation are chosen from the main menu and stored', async () => {
  const userData = fs.mkdtempSync(path.join(os.tmpdir(), 'refocus-e2e-'));
  let { app, page } = await launch(userData);
  try {
    // First-run setup, by the shortest way: the pet screen is part of the app shell.
    await page.evaluate(() => window.refocus.invoke('dev.configure', { sim_camera: true, sim_mic: true }));
    await page.evaluate(() => window.refocus.invoke('calibration.prepare'));
    await page.evaluate(() => window.refocus.invoke('calibration.start'));
    await waitFor('baseline', () => state(page), (s) => s.calibration.has_baseline, 30_000);
    await page.evaluate(() => window.refocus.invoke('onboarding.complete'));
    expect(await settings(page)).toMatchObject({ lcd_design: 'round', lcd_flip: false });

    // From the main menu.
    const menu = page.getByRole('navigation', { name: '주 메뉴' });
    await menu.getByRole('link', { name: '펫' }).click();
    await expect(page.getByRole('heading', { name: '펫', level: 1 })).toBeVisible();
    await expect(menu.getByRole('link', { name: '펫' })).toHaveAttribute('aria-current', 'page');

    const designs = page.getByRole('group', { name: '눈 디자인' });
    await expect(designs.getByRole('radio')).toHaveCount(5);
    await expect(designs.getByRole('radio', { name: /둥근 눈/ })).toBeChecked();
    if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'pet-01-default.png'), fullPage: true });

    // A design: the click goes renderer → main → backend, and the stored setting changes.
    // The radio itself lies, unseen, over its whole card, so it is what a click on the card reaches.
    // click(), not check(): the radio shows the stored setting, so it turns only when the
    // backend has answered. check() looks once, right after the click, and fails if that answer
    // is a moment late; the expectation below waits for it.
    await designs.getByRole('radio', { name: /고양이/ }).click();
    await expect(designs.getByRole('radio', { name: /고양이/ })).toBeChecked();
    await expect(page.getByText('고양이', { exact: true }).first()).toBeVisible();
    await waitFor('design stored', () => settings(page), (s) => s.lcd_design === 'cat', 10_000);

    // The orientation, on the same screen.
    const flip = page.getByRole('switch', { name: '화면 위아래 뒤집기' });
    await expect(flip).toHaveAttribute('aria-checked', 'false');
    await flip.click();
    await expect(flip).toHaveAttribute('aria-checked', 'true');
    await waitFor('orientation stored', () => settings(page), (s) => s.lcd_flip === true, 10_000);
    await expect(page.getByText('전원(USB) 단자가 오른쪽')).toBeVisible();
    if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'pet-02-cat-flipped.png'), fullPage: true });

    // The settings screen points here; it no longer has the controls itself.
    await menu.getByRole('link', { name: '환경 설정' }).click();
    await expect(page.getByRole('heading', { name: '환경 설정', level: 1 })).toBeVisible();
    expect(await page.getByRole('switch', { name: '화면 위아래 뒤집기' }).count()).toBe(0);
    await page.getByRole('button', { name: '펫 열기' }).click();
    await expect(page.getByRole('heading', { name: '펫', level: 1 })).toBeVisible();

    // Nothing was captured by any of this.
    const snap = await state(page);
    expect(snap.devices.camera.state).toBe('off');
    expect(snap.devices.mic.state).toBe('off');

    // After a restart the choice is what the screen shows.
    await quit(app);
    ({ app, page } = await launch(userData));
    expect(await settings(page)).toMatchObject({ lcd_design: 'cat', lcd_flip: true });
    await page.getByRole('navigation', { name: '주 메뉴' }).getByRole('link', { name: '펫' }).click();
    await expect(page.getByRole('group', { name: '눈 디자인' }).getByRole('radio', { name: /고양이/ })).toBeChecked();
    await expect(page.getByRole('switch', { name: '화면 위아래 뒤집기' })).toHaveAttribute('aria-checked', 'true');
  } finally {
    await quit(app);
    // The profile of this run only; a file the backend still holds is left to the temp folder.
    await new Promise((r) => setTimeout(r, 1500));
    try {
      fs.rmSync(userData, { recursive: true, force: true, maxRetries: 5, retryDelay: 500 });
    } catch {
      /* still locked: not this test's verdict */
    }
  }
});
