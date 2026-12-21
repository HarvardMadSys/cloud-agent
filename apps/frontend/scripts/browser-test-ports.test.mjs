import { describe, expect, it } from 'vitest';
import {
  browserTestBaseURL,
  browserTestWorkers,
  DEFAULT_BROWSER_TEST_WORKERS,
  parseBrowserTestPorts,
  refuseWorkersFlag,
} from './browser-test-ports.mjs';

describe('browser test ports', () => {
  it('reads one port per worker, in order', () => {
    expect(parseBrowserTestPorts('4321,4322,4323')).toEqual([4_321, 4_322, 4_323]);
    expect(browserTestBaseURL(4_321)).toBe('http://127.0.0.1:4321');
  });

  it.each([undefined, '', '0', '65536', '4321,x', '4321,4321', '43.5'])(
    'refuses %j, which would give two workers one fixture or none',
    (value) => {
      expect(() => parseBrowserTestPorts(value)).toThrow('npm run test:browser');
    },
  );

  it('runs the default number of workers, but leaves the app a CPU', () => {
    expect(browserTestWorkers(undefined, 4)).toBe(DEFAULT_BROWSER_TEST_WORKERS);
    expect(browserTestWorkers('', 64)).toBe(DEFAULT_BROWSER_TEST_WORKERS);
    expect(browserTestWorkers(undefined, 2)).toBe(1);
    expect(browserTestWorkers(undefined, 1)).toBe(1);
  });

  it('takes CLOUD_AGENT_E2E_WORKERS when it is a positive integer', () => {
    expect(browserTestWorkers('1', 4)).toBe(1);
    expect(browserTestWorkers('6', 4)).toBe(6);
    for (const value of ['0', '-1', '2.5', 'three']) {
      expect(() => browserTestWorkers(value, 4)).toThrow('CLOUD_AGENT_E2E_WORKERS');
    }
  });

  it.each([['--workers=4'], ['--workers', '4'], ['-j4'], ['-j', '2'], ['-j50%']])(
    'refuses Playwright’s worker flag in %j, which would start a worker with no fixture',
    (...args) => {
      expect(() => refuseWorkersFlag(['e2e/landing.spec.ts', ...args])).toThrow(
        'CLOUD_AGENT_E2E_WORKERS',
      );
    },
  );

  it('passes other arguments through', () => {
    expect(() =>
      refuseWorkersFlag(['e2e/landing.spec.ts', '--grep', 'jobs', '--project=chromium', '-x']),
    ).not.toThrow();
  });
});
