// `npm run look` (scripts/look.mjs): the browser tests' app and fixtures, with the screens of
// `look.screens.ts` in place of the tests.
import path from 'node:path';
import { defineConfig } from '@playwright/test';
import base from '../playwright.config';

export default defineConfig({
  ...base,
  testDir: '.',
  testMatch: 'look.screens.ts',
  fullyParallel: true,
  forbidOnly: false,
  retries: 0,
  timeout: 120_000,
  reporter: 'list',
  outputDir: '../test-results/look',
  use: {
    ...base.use,
    trace: 'off',
    // Without these, two runs of one build draw some edges a shade apart.
    launchOptions: { args: ['--disable-partial-raster', '--num-raster-threads=1'] },
    actionTimeout: 10_000,
    reducedMotion: 'reduce',
    timezoneId: 'UTC',
  },
  webServer: {
    ...Object(base.webServer),
    cwd: path.join(__dirname, '..'),
    // It builds the app first, which takes minutes on a busy machine.
    timeout: 900_000,
  },
});
