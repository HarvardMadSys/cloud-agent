// Chromium fails every request still waiting for a connection with net::ERR_NETWORK_CHANGED when
// the host's addresses change, as they do on a shared CI runner when other jobs start or stop
// containers. A spec that uses this `test` and allows one retry reruns an attempt that saw such an
// abort; the retry of any other failure fails at once.
//
// Every spec takes `test` from here, so this is also where a worker is pointed at its own API
// fixture: the worker of parallel index N talks to the Nth port of CLOUD_AGENT_E2E_PORTS,
// reset before each test.
import { access, mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { expect, test as base, type BrowserContext } from '@playwright/test';
import { browserTestBaseURL, parseBrowserTestPorts } from '../scripts/browser-test-ports.mjs';

const ports = parseBrowserTestPorts(process.env.CLOUD_AGENT_E2E_PORTS);

export const test = base.extend<{ networkChange: void; freshFixture: void }>({
  baseURL: async ({}, provide, testInfo) => {
    const port = ports[testInfo.parallelIndex];
    if (port === undefined) {
      throw new Error(`No API fixture port for worker ${testInfo.parallelIndex}`);
    }
    await provide(browserTestBaseURL(port));
  },
  networkChange: [
    async ({ browser, context }, use, testInfo) => {
      // Each attempt runs in a new worker, so the evidence is handed on in a file.
      const evidence = path.join(testInfo.project.outputDir, '.network-changed', testInfo.testId);
      if (testInfo.retry > 0) {
        await access(evidence).catch(() => {
          throw new Error('Not retried: no network change aborted the failed attempt.');
        });
      }
      let aborted = false;
      const watch = (watched: BrowserContext) => {
        watched.on('requestfailed', (request) => {
          if (request.failure()?.errorText === 'net::ERR_NETWORK_CHANGED') aborted = true;
        });
      };
      watch(context);
      browser.on('context', watch);
      try {
        await use();
      } finally {
        browser.off('context', watch);
      }
      if (aborted && testInfo.status !== testInfo.expectedStatus) {
        await mkdir(path.dirname(evidence), { recursive: true });
        await writeFile(evidence, '');
      }
    },
    { auto: true },
  ],
  freshFixture: [
    async ({ request }, use) => {
      expect((await request.post('/__fixture/reset')).ok()).toBe(true);
      await use();
    },
    { auto: true },
  ],
});

export { expect };
