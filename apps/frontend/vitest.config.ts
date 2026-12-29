import { readdirSync, readFileSync } from 'node:fs';
import { availableParallelism } from 'node:os';
import { join, relative, resolve } from 'node:path';
import { defineConfig } from 'vitest/config';

import { VITEST_TEST_EXCLUDE, VITEST_TEST_INCLUDE } from './test-discovery.mjs';

/**
 * The trusted runners share one 20-core host, where taking every core starved the jobs beside this
 * one; eight takes the suite from 27 s to about 35 s there.
 */
const MAX_WORKERS = 8;

const FRONTEND_DIR = __dirname;

// `process.env` (including `TZ` via `inTimeZone`) is shared across worker threads, so tests that
// mutate environment variables run in isolated child processes (`pool: 'forks'`).
const FORKS_REQUIRED = /\b(?:process\.env|vi\.stubEnv|inTimeZone)\b|test\/timeZone/;

// Test helpers that install module mocks, spies, fake timers, or global shims on import.
const INDIRECT_MOCK_HELPERS =
  /\b(?:jobDetailPage|turnReads|dictionaryChunk|heldFrames|mediaTestSupport|nearViewTestSupport|platformTestSupport|searchParamsTestFixtures|sideChatPage|sideChatTestSupport|fakePollTimers|setBrowserLocale|setBrowserNumberLocale|loadDictionary|loadCoreDictionary|loadAdminDictionary)\b/;

// Shared isolation triggers: mocks, timers, prototype/global mutations, or Node host I/O.
const COMMON_ISOLATION_REQUIRED =
  /\b(?:vi\.(?:mock|doMock|unmock|doUnmock|mocked|resetModules|stubGlobal|stubEnv|spyOn|useFakeTimers)|process\.env|Object\.(?:defineProperty|defineProperties|setPrototypeOf)|Reflect\.(?:defineProperty|deleteProperty|set|setPrototypeOf)|(?:globalThis|global)\s*(?:\.|\[))|\bIntl\.\w+\s*=(?!=)|\.prototype\b|['"](?:node:)?(?:fs|child_process)(?:\/promises)?['"]/;

// Pure mock- and global-free `.test.ts` files under `src/` can safely share a Node worker context
// (`isolate: false`), avoiding repeated setup/dictionary loading across files.
const NODE_ISOLATION_REQUIRED = new RegExp(
  `${COMMON_ISOLATION_REQUIRED.source}|\\b(?:window|document|localStorage|sessionStorage|history|location|navigator|fetch)\\b|@vitest-environment`,
);

// Pure mock-, timer-, and global-mutation-free `jsdom` `.test.tsx` files under `src/` can share a
// `jsdom` worker (`isolate: false`), avoiding repeated jsdom environment creation and setup loads.
const DOM_ISOLATION_REQUIRED = new RegExp(
  `${COMMON_ISOLATION_REQUIRED.source}|\\b(?:localStorage|sessionStorage|document\\.cookie|history\\.(?:replaceState|pushState)|location|matchMedia|ResizeObserver|IntersectionObserver|BroadcastChannel)\\b|\\b(?:window|document|navigator|console|URL|Blob|File|crypto|performance)\\s*(?:\\.[A-Za-z_$][\\w$]*|\\[\\s*[^\\]]+\\s*\\])\\s*=(?!=)`,
);

function classifySrcTests(dir: string): {
  pureNode: string[];
  pureDom: string[];
  forksOnly: string[];
} {
  const pureNode: string[] = [];
  const pureDom: string[] = [];
  const forksOnly: string[] = [];
  const walk = (current: string) => {
    for (const entry of readdirSync(current, { withFileTypes: true })) {
      const full = join(current, entry.name);
      if (entry.isDirectory()) {
        if (entry.name !== 'node_modules') walk(full);
        continue;
      }
      const isNodeTest = entry.name.endsWith('.test.ts');
      const isDomTest = entry.name.endsWith('.test.tsx');
      if (!isNodeTest && !isDomTest) continue;
      const rel = relative(FRONTEND_DIR, full).replace(/\\/g, '/');
      const content = readFileSync(full, 'utf8');
      if (FORKS_REQUIRED.test(content)) {
        forksOnly.push(rel);
        continue;
      }
      if (INDIRECT_MOCK_HELPERS.test(content)) continue;
      if (isNodeTest && !NODE_ISOLATION_REQUIRED.test(content)) {
        pureNode.push(rel);
      } else if (
        isDomTest &&
        content.includes('@vitest-environment jsdom') &&
        !DOM_ISOLATION_REQUIRED.test(content)
      ) {
        pureDom.push(rel);
      }
    }
  };
  walk(dir);
  return { pureNode, pureDom, forksOnly };
}

const {
  pureNode: PURE_NODE_TESTS,
  pureDom: PURE_DOM_TESTS,
  forksOnly: SRC_FORKS_TESTS,
} = classifySrcTests(join(FRONTEND_DIR, 'src'));

// Script tests spawn child processes or touch the filesystem; env/TZ tests need process isolation.
const FORKS_ONLY_TESTS = [
  'scripts/**/*.{test,spec}.{js,jsx,ts,tsx,cjs,cjsx,cts,ctsx,mjs,mjsx,mts,mtsx}',
  ...SRC_FORKS_TESTS,
];

export default defineConfig({
  css: {
    postcss: {
      plugins: [],
    },
  },
  test: {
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
    projects: [
      {
        extends: true,
        test: {
          name: 'node-pure',
          pool: 'threads',
          environment: 'node',
          isolate: false,
          include: PURE_NODE_TESTS,
          exclude: VITEST_TEST_EXCLUDE,
        },
      },
      {
        extends: true,
        test: {
          name: 'dom-pure',
          pool: 'threads',
          environment: 'jsdom',
          isolate: false,
          include: PURE_DOM_TESTS,
          exclude: VITEST_TEST_EXCLUDE,
        },
      },
      {
        extends: true,
        test: {
          name: 'forks',
          pool: 'forks',
          include: FORKS_ONLY_TESTS,
          exclude: VITEST_TEST_EXCLUDE,
        },
      },
      {
        extends: true,
        test: {
          name: 'isolated',
          pool: 'threads',
          include: VITEST_TEST_INCLUDE,
          exclude: [
            ...VITEST_TEST_EXCLUDE,
            ...PURE_NODE_TESTS,
            ...PURE_DOM_TESTS,
            ...FORKS_ONLY_TESTS,
          ],
        },
      },
    ],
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
