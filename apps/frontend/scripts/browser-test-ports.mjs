// The browser suite runs one Playwright worker per API fixture. Each worker
// gets a loopback port of its own, served by its own fixture in front of the
// one production app, so a test that resets or reads the fixture's state
// never sees another worker's. `run-browser-tests.mjs` reserves the ports and
// hands them on in CLOUD_AGENT_E2E_PORTS; the Playwright config, the fixture
// server and the specs' `test` all read them from there.

import { availableParallelism } from 'node:os';

/**
 * Workers when CLOUD_AGENT_E2E_WORKERS does not say.
 *
 * A hosted CI VM has four CPUs, and one worker kept less than one of them
 * busy: the suite waits on the browser and its timers far more than it
 * computes. On four CPUs (2026-12-21, 183 tests) one worker took 3.5 minutes,
 * two 1.9, three 1.7 and four 1.6. A file's tests stay on one worker, so the
 * longest file, about a minute, bounds the run; past three, workers only take
 * CPU from the app server and the timed tests.
 */
export const DEFAULT_BROWSER_TEST_WORKERS = 3;

export function browserTestWorkers(
  raw = process.env.CLOUD_AGENT_E2E_WORKERS,
  cpus = availableParallelism(),
) {
  if (raw === undefined || raw === '')
    return Math.max(1, Math.min(DEFAULT_BROWSER_TEST_WORKERS, cpus - 1));
  const workers = Number(raw);
  if (!Number.isInteger(workers) || workers < 1) {
    throw new Error(
      `CLOUD_AGENT_E2E_WORKERS must be a positive integer, not ${JSON.stringify(raw)}`,
    );
  }
  return workers;
}

/**
 * Playwright's own worker flag overrides the config's one worker per port, and
 * a worker past the last port has no fixture: every test it runs fails. Refuse
 * the flag before reserving ports and point at the variable that sets both.
 */
export function refuseWorkersFlag(args) {
  const flag = args.find((arg) => /^(-j\d*%?|--workers(=.*)?)$/.test(arg));
  if (flag !== undefined) {
    throw new Error(
      `Set CLOUD_AGENT_E2E_WORKERS instead of passing ${flag}: each worker needs an API fixture port, reserved before Playwright starts.`,
    );
  }
}

export function parseBrowserTestPorts(value) {
  const ports = String(value ?? '')
    .split(',')
    .filter((part) => part !== '')
    .map(Number);
  if (
    ports.length === 0 ||
    ports.some((port) => !Number.isInteger(port) || port < 1 || port > 65_535) ||
    new Set(ports).size !== ports.length
  ) {
    throw new Error(
      'Run browser regressions with npm run test:browser (allocates an isolated port per worker).',
    );
  }
  return ports;
}

export function browserTestBaseURL(port) {
  return `http://127.0.0.1:${port}`;
}
