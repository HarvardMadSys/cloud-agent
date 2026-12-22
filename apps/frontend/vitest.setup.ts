/**
 * No unit test may reach the network: a forgotten mock would send real requests, and one that
 * resolves after the environment is torn down throws where no test can catch it.
 */
import { configure } from '@testing-library/react';
import { afterEach, beforeEach, vi } from 'vitest';
import { forgetComposerConfig } from './src/components/features/agents/composer/keptComposerConfig';
import { clearAccountResources } from './src/components/features/profile/accountResource';
import { resetAccountNames } from './src/app/(agents)/admin/accountNames';
import { resetServerReach } from './src/lib/api/serverReach';
// All the English: a test may render a part without the page that brings its strings.
import './src/lib/i18n/dictionaries/en';

vi.mock('@/lib/api/accountLookup', () => ({
  lookupAccounts: vi.fn(async () => ({ accounts: [] })),
}));
// Tests see host ids, not names, and turns that start, unless they say otherwise.
vi.mock('@/lib/api/serverNames', () => ({
  getServerNames: vi.fn(async () => new Map()),
}));

vi.mock('@/lib/api/queueStatus', () => ({
  getQueueStatus: vi.fn(async () => ({ stalled: null, at_running_turn_cap: false })),
  getAdminQueueStatus: vi.fn(async () => ({ alarm: '', queue: {}, checked_at: '' })),
}));

// The default 1 s failed correct renders on a busy CI host.
configure({ asyncUtilTimeout: 5_000 });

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
  // A config one test's composer read must not answer the next test's.
  forgetComposerConfig();
  resetAccountNames();
  // An outage one test reported must not reach the next, and no test asks the liveness check.
  resetServerReach(async () => false);
  blocked = [];
  vi.stubGlobal('fetch', vi.fn(blockedFetch));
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
