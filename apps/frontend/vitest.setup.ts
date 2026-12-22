/**
 * No unit test may reach the network.
 *
 * A component that fetches on mount will do it for real if the test forgets to
 * mock the call — and the default API base is a live gateway, so the suite was
 * sending requests to it on every CI run, and would do the same from every
 * contributor's machine. It is also how the suite acquired its one flake: a
 * real request can resolve after Vitest has torn the environment down, and the
 * setState that follows reaches for a `window` that no longer exists, throwing
 * where no test can catch it.
 *
 * Failing loudly here turns "someone forgot a mock" from an intermittent,
 * environment-dependent crash into a named error at the call site.
 */
import { configure } from '@testing-library/react';
import { afterEach, beforeEach, vi } from 'vitest';
import { forgetComposerConfig } from './src/components/features/agents/composer/keptComposerConfig';
import { clearAccountResources } from './src/components/features/profile/accountResource';
import { resetAccountNames } from './src/app/(agents)/admin/accountNames';
import { resetServerReach } from './src/lib/api/serverReach';

// Admin tables name the accounts behind the ids they show. Tests about those
// tables see the ids unless they say otherwise with
// `vi.mocked(lookupAccounts).mockResolvedValue(...)`.
vi.mock('@/lib/api/accountLookup', () => ({
  lookupAccounts: vi.fn(async () => ({ accounts: [] })),
}));
// Sandboxes name each host by its server; tests see host ids unless they say otherwise.
vi.mock('@/lib/api/serverNames', () => ({
  getServerNames: vi.fn(async () => new Map()),
}));

// A waiting turn and every admin page ask whether turns are starting. Tests
// see that they are unless they say otherwise.
vi.mock('@/lib/api/queueStatus', () => ({
  getQueueStatus: vi.fn(async () => ({ stalled: null, at_running_turn_cap: false })),
  getAdminQueueStatus: vi.fn(async () => ({ alarm: '', queue: {}, checked_at: '' })),
}));

// `findBy*` and `waitFor` give up after 1 s by default. That is a wait for a
// render, not a requirement on it, and on a busy CI host a render that is
// correct took longer: an admin page whose mocked data always shows "3.73 s"
// failed to find that link. A wait that is part of what a test checks passes
// its own `timeout`.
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
  // An outage one test reported must not dim or retry in the next. No test
  // reaches the liveness check either: an outage lasts until a read is
  // answered, unless the test gives a check of its own.
  resetServerReach(async () => false);
  blocked = [];
  vi.stubGlobal('fetch', vi.fn(blockedFetch));
});

// A step opened in the inspector is in the page's fragment (`useStepLink`), and
// jsdom keeps one address for every test in a file: without this, the next
// task page a test renders would open that step.
afterEach(() => {
  if (typeof window === 'undefined' || !window.location.hash) return;
  window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}`);
});

// Components catch their own fetch errors and render an error state, so
// throwing above is not enough on its own — a forgotten mock would still pass
// silently. Fail the test that made the call.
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
