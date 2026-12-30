/**
 * No unit test may reach the network: a forgotten mock would send real requests, and one that
 * resolves after the environment is torn down throws where no test can catch it.
 */
import { setImmediate as nextTask } from 'node:timers/promises';
import { threadId } from 'node:worker_threads';
import { cleanup, configure, getConfig } from '@testing-library/react';
import { afterEach, beforeEach, vi } from 'vitest';
import { clearAccountResources } from './src/components/features/profile/accountResource';
import { resetRequestFacts } from './src/components/providers/requestFacts';
import { resetAccountNames } from './src/app/(agents)/admin/accountNames';
import { resetOpeningReads } from './src/lib/api/openingReads';
import { resetServerReach } from './src/lib/api/serverReach';
// All the English: a test may render a part without the page that brings its strings.
import './src/lib/i18n/dictionaries/en';

vi.mock('@/lib/api/accountLookup', () => ({
  lookupAccounts: vi.fn(async () => ({ accounts: [] })),
}));
// Tests see host ids, not names, and turns that start, unless they say otherwise.
vi.mock('@/lib/api/compute', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./src/lib/api/compute')>()),
  getComputeServers: vi.fn(async () => ({
    allocations: [],
    hosts: [],
    active_host: null,
    observed_at: '',
  })),
}));

vi.mock('@/lib/api/queueStatus', () => ({
  getQueueStatus: vi.fn(async () => ({
    stalled: null,
    at_running_turn_cap: false,
    waits_for_disk_space: false,
    sandbox_restore_failed: false,
  })),
  getAdminQueueStatus: vi.fn(async () => ({
    alarm: '',
    queue: {},
    servers_to_update: [],
    removed_servers: [],
    checked_at: '',
  })),
}));

// Nimbo asks how loaded the service is wherever New task is drawn: normal, unless a test says.
vi.mock('@/lib/api/serviceLoad', () => ({ getServiceLoad: vi.fn(async () => 'normal') }));

// The default 1 s failed correct renders on a busy CI host.
configure({ asyncUtilTimeout: 5_000 });

// React draws what arrives outside `act` in tasks of its own: the draw, its effects, and what those
// set. `findBy…` and `waitFor` give it one task after they find what they look for, so on a busy
// host a test looked at a page that was still being drawn. Ten has been enough for every test. Fake
// timers do not hold these back. Wrapped once: a shared worker keeps the configuration from one
// test file to the next.
const { asyncWrapper } = getConfig();
if (!('drawsFirst' in asyncWrapper)) {
  const drawnFirst: typeof asyncWrapper = (find) =>
    asyncWrapper(async () => {
      const found = await find();
      for (let task = 0; task < 10; task += 1) await nextTask();
      return found;
    });
  configure({ asyncWrapper: Object.assign(drawnFirst, { drawsFirst: true }) });
}

// Node's BroadcastChannel, which jsdom leaves in place, reaches every worker thread of the run: a
// signed-in page in one test file made a page in another read its session again. Each thread gets
// channel names of its own. Wrapped once, so that a shared worker keeps one set of names.
const Channel = globalThis.BroadcastChannel as typeof BroadcastChannel & { ownNames?: true };
if (!Channel.ownNames) {
  globalThis.BroadcastChannel = class extends Channel {
    static readonly ownNames = true;
    constructor(name: string) {
      super(`${threadId}:${name}`);
    }
  };
}

let blocked: string[] = [];

function blockedFetch(input: RequestInfo | URL): never {
  const url = typeof input === 'string' ? input : String((input as Request).url ?? input);
  blocked.push(url);
  throw new Error(
    `Unit tests must not reach the network, but something requested ${url}. ` +
      "Mock the API module for this test (vi.mock('@/lib/api/...')).",
  );
}

beforeEach(() => {
  clearAccountResources();
  resetAccountNames();
  // Each test loads its own document.
  resetRequestFacts();
  // An outage one test reported must not reach the next, and no test asks the liveness check.
  resetServerReach(async () => false);
  resetOpeningReads();
  blocked = [];
  vi.stubGlobal('fetch', vi.fn(blockedFetch));
});

// Clean up rendered DOM between tests (required for shared-context `isolate: false` pools as well
// as files that omit an explicit `afterEach(cleanup)`), and clear `announce`'s live region.
afterEach(() => {
  if (typeof document === 'undefined') return;
  cleanup();
  document.querySelector('body > [role="status"].sr-only')?.remove();
  if (document.title) document.title = '';
  if (document.documentElement.lang) document.documentElement.lang = '';
});

// jsdom keeps one address for every test in a file, and an open step is in its fragment.
afterEach(() => {
  if (typeof window === 'undefined' || !window.location.hash) return;
  window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}`);
});

// Components catch their own fetch errors, so throwing above is not enough on its own.
afterEach(() => {
  const attempted = blocked;
  blocked = [];
  if (attempted.length > 0) {
    throw new Error(
      `This test reached the network for: ${[...new Set(attempted)].join(', ')}. ` +
        'Mock the API module it uses.',
    );
  }
});
