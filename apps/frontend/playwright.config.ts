import { defineConfig, devices } from '@playwright/test';
import { signedInState } from './e2e/session';
import { browserTestBaseURL, parseBrowserTestPorts } from './scripts/browser-test-ports.mjs';

// One worker per port: each port is an API fixture of its own (`e2e/network-change.ts`).
const ports = parseBrowserTestPorts(process.env.CLOUD_AGENT_E2E_PORTS);

export default defineConfig({
  testDir: './e2e',
  testMatch: '**/*.spec.ts',
  fullyParallel: false,
  workers: ports.length,
  // One retry in CI, for the host: Chromium aborts in-flight requests when a Docker network changes
  // (`net::ERR_NETWORK_CHANGED`). Unless the failed attempt saw that abort, the specs' `test`
  // (e2e/network-change.ts) fails the retry too, which then only records a trace.
  retries: process.env.CI ? 1 : 0,
  forbidOnly: Boolean(process.env.CI),
  timeout: 30_000,
  expect: { timeout: 10_000 },
  reporter: [['list'], ['html', { open: 'never' }]],
  use: {
    baseURL: browserTestBaseURL(ports[0]),
    // Not the machine's, which differs between the servers of CI and moves a time typed in a test.
    timezoneId: 'UTC',
    // Tracing every test took a quarter of the suite's time in CI, all of it thrown away when the
    // test passed. A local run has no retry to trace.
    trace: process.env.CI ? 'on-first-retry' : 'retain-on-failure',
    screenshot: 'only-on-failure',
    serviceWorkers: 'block',
    // Signed in; a spec of the signed-out pages takes the cookie away. Cookies are kept per host,
    // not per port.
    storageState: signedInState(browserTestBaseURL(ports[0])),
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: {
    command: 'node e2e/server.mjs',
    // The fixtures listen in port order, so the last one answering means that every one does.
    url: `${browserTestBaseURL(ports[ports.length - 1])}/__fixture/health`,
    reuseExistingServer: false,
    timeout: 240_000,
    gracefulShutdown: { signal: 'SIGTERM', timeout: 5_000 },
  },
});
