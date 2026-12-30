import { defineConfig } from '@playwright/test';

// E2E / Windows (PRD 11): drives the real Electron app (dev build) with simulated inputs.
// Native tray clicks and "on top of another app" are verified separately on real hardware.
export default defineConfig({
  testDir: './e2e',
  timeout: 330_000, // the reference scenario waits a real minute for a confirmation (DEC-054)
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list']],
  outputDir: './e2e-results',
});
