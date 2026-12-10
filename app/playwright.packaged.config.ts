import { defineConfig } from '@playwright/test';

// Smoke test of the packaged app (release/win-unpacked or an installed copy). Kept apart from
// ./e2e, which drives the dev build with simulated inputs: a packaged app has no simulation.
export default defineConfig({
  testDir: './e2e-packaged',
  timeout: 240_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list']],
  outputDir: './e2e-results',
});
