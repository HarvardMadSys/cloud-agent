// One Playwright worker per API fixture, each on a loopback port of its own in front of the one
// production app, so that no test sees another worker's state.

import { availableParallelism } from 'node:os';

/**
 * On four CPUs (2026-12-21, 183 tests) one worker took 3.5 minutes, two 1.9, three 1.7 and four
 * 1.6: the longest file bounds the run.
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

/** Playwright's own flag could start a worker past the last port, which has no fixture. */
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
