import { availableParallelism } from 'node:os';
import { resolve } from 'node:path';
import { defineConfig } from 'vitest/config';

import { VITEST_TEST_EXCLUDE, VITEST_TEST_INCLUDE } from './test-discovery.mjs';

/**
 * The trusted runners share one 20-core host, where taking every core starved the jobs beside this
 * one; eight takes the suite from 27 s to about 35 s there.
 */
const MAX_WORKERS = 8;

export default defineConfig({
  test: {
    include: VITEST_TEST_INCLUDE,
    exclude: VITEST_TEST_EXCLUDE,
    setupFiles: ['./vitest.setup.ts'],
    maxWorkers: Math.min(availableParallelism(), MAX_WORKERS),
    // The default 5 s failed correct tests that waited for a CPU on a shared CI host.
    testTimeout: 20_000,
    // Node 25+ exposes experimental Web Storage globals, which make Vitest skip jsdom's. Older
    // releases do not recognize this flag.
    execArgv:
      Number.parseInt(process.versions.node.split('.')[0] ?? '0', 10) >= 25
        ? ['--no-experimental-webstorage']
        : [],
  },
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src'),
    },
  },
  oxc: {
    jsx: { runtime: 'automatic' },
  },
});
