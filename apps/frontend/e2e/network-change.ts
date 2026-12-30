// Chromium fails every request still waiting for a connection with net::ERR_NETWORK_CHANGED when
// the host's addresses change, as they do on a shared CI runner when other jobs start or stop
// containers. A spec that uses this `test` and allows one retry reruns an attempt that saw such an
// abort. The retry of any other failure only records a trace, which CI does not do on the first
// attempt (playwright.config.ts), and fails whatever happens in it.
//
// Every spec takes `test` from here, so this is also where a worker is pointed at its own API
// fixture: the worker of parallel index N talks to the Nth port of CLOUD_AGENT_E2E_PORTS,
// reset before each test.
import { access, mkdir, readdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { expect, test as base, type BrowserContext } from '@playwright/test';
import { browserTestBaseURL, parseBrowserTestPorts } from '../scripts/browser-test-ports.mjs';
import { nimboKnowsReader, type NimboMemory } from './nimboSeen';

const ports = parseBrowserTestPorts(process.env.CLOUD_AGENT_E2E_PORTS);

/** An app that fails every test must not take twice as long to say so. */
const MOST_TRACED = 10;

/** Whether this failed test is among the first to run again for a trace. */
async function takesTrace(directory: string, testId: string): Promise<boolean> {
  await mkdir(directory, { recursive: true });
  if ((await readdir(directory)).length >= MOST_TRACED) return false;
  await writeFile(path.join(directory, testId), '');
  return true;
}

export const test = base.extend<{
  networkChange: void;
  freshFixture: void;
  /** What Nimbo remembers of the reader; null for a browser it has never seen. */
  nimboMemory: NimboMemory | null;
  nimboMet: void;
}>({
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
      const { outputDir } = testInfo.project;
      const evidence = path.join(outputDir, '.network-changed', testInfo.testId);
      if (testInfo.retry > 0) {
        const excused = await access(evidence).then(
          () => true,
          () => false,
        );
        if (!excused) {
          if (await takesTrace(path.join(outputDir, '.traced'), testInfo.testId)) await use();
          throw new Error(
            'Failed in the first attempt, which no network change aborted. This one only records a trace.',
          );
        }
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
        // A test may end while a route of its own still reads the answer it passes on.
        const ignoreErrors = { behavior: 'ignoreErrors' } as const;
        await Promise.all([context, ...context.pages()].map((at) => at.unrouteAll(ignoreErrors)));
      }
      if (aborted && testInfo.status !== testInfo.expectedStatus) {
        await mkdir(path.dirname(evidence), { recursive: true });
        await writeFile(evidence, '');
      }
    },
    { auto: true },
  ],
  nimboMemory: [{}, { option: true }],
  // Nimbo greets a reader it sees for the first time and has a line for the night and the new year
  // (`nimbo/sources/`). A test of anything else starts with a Nimbo that has said them.
  nimboMet: [
    async ({ context, nimboMemory }, use) => {
      if (nimboMemory) await nimboKnowsReader(context, nimboMemory);
      await use();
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
