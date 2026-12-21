import { defineConfig, devices } from '@playwright/test';
import { signedInState } from './e2e/session';
import { browserTestBaseURL, parseBrowserTestPorts } from './scripts/browser-test-ports.mjs';

// One worker per port: each port is an API fixture of its own, and the specs'
// `test` (e2e/network-change.ts) points a worker's pages and requests at the
// port of its parallel index.
const ports = parseBrowserTestPorts(process.env.CLOUD_AGENT_E2E_PORTS);

export default defineConfig({
  testDir: './e2e',
  testMatch: '**/*.spec.ts',
  // A file's tests still run in order on one worker; files are spread over
  // the workers.
  fullyParallel: false,
  workers: ports.length,
  // One retry in CI, for the host rather than the app: the trusted runners
  // share a host whose other jobs create and remove Docker networks, and
  // Chromium aborts in-flight requests when the host's interfaces change
  // (`net::ERR_NETWORK_CHANGED`). On 2026-11-04 that failed a page chunk and a
  // test that passes in 1.3 s timed out on the error page. Every spec takes
  // `test` from e2e/network-change.ts (lint enforces it), whose retry fails at
  // once unless the failed attempt saw that abort, so an ordinary failure is
  // never retried. Playwright reports a test that needed the retry as flaky.
  retries: process.env.CI ? 1 : 0,
  forbidOnly: Boolean(process.env.CI),
  timeout: 30_000,
  expect: { timeout: 10_000 },
  reporter: [['list'], ['html', { open: 'never' }]],
  use: {
    baseURL: browserTestBaseURL(ports[0]),
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    serviceWorkers: 'block',
    // The fixture's browser is signed in, and holds the cookie that says so
    // (e2e/session.ts); a spec of the signed-out pages takes it away. A
    // cookie is kept per host, not per port, so it holds for every fixture.
    storageState: signedInState(browserTestBaseURL(ports[0])),
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: {
    command: 'node e2e/server.mjs',
    // The fixtures listen in the order of their ports, so the last one
    // answering means every one does.
    url: `${browserTestBaseURL(ports[ports.length - 1])}/__fixture/health`,
    reuseExistingServer: false,
    timeout: 240_000,
    gracefulShutdown: { signal: 'SIGTERM', timeout: 5_000 },
  },
});
