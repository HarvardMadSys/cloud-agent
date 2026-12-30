// @vitest-environment jsdom
// Each page is a separate instance of the modules, since a file that one got stays there.
import { act, cleanup, render } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';

import type { StreamAgentChangesOptions } from '@/lib/api/agentChanges';

const shared = vi.hoisted(() => ({
  user: null as { id: string } | null,
  fileIsThere: false,
  streams: [] as StreamAgentChangesOptions[],
  /** Whose stream was asked for, at each draw. */
  accounts: [] as (string | undefined)[],
}));
vi.mock('@/components/providers', () => ({ useAuth: () => ({ state: { user: shared.user } }) }));
vi.mock('@/lib/api/agentChanges', () => ({
  streamAgentChanges: (options: StreamAgentChangesOptions) => {
    shared.streams.push(options);
    return new Promise(() => undefined);
  },
}));

/** The stream's file, which cannot be had at first, for the modules of a new page. */
function mockFile() {
  vi.doMock('./agentPush', async (original) => {
    const actual = await original<typeof import('./agentPush')>();
    return {
      ...actual,
      useAgentChangeStream: (userId: string | undefined) => {
        shared.accounts.push(userId);
        actual.useAgentChangeStream(userId);
      },
    };
  });
  vi.doMock('./AgentChangeStream', async (original) => {
    const actual = await original<typeof import('./AgentChangeStream')>();
    return {
      get AgentChangeStream() {
        if (!shared.fileIsThere) throw new Error('Loading chunk failed');
        return actual.AgentChangeStream;
      },
    };
  });
}

const settle = () => act(async () => new Promise((resolve) => setTimeout(resolve, 50)));

/** Opens a page that cannot have the stream's file yet. */
async function open(id: string) {
  cleanup();
  vi.resetModules();
  mockFile();
  const { DeferredAgentChangeStream } = await import('./DeferredAgentChangeStream');
  const records = await import('./pushedRecords');
  const { fetchWithAuth } = await import('@/lib/api/client');
  shared.user = { id };
  const view = render(<DeferredAgentChangeStream />);
  await settle();
  return {
    ...records,
    fetchWithAuth,
    signedInAs: (next: string | null) => {
      shared.user = next === null ? null : { id: next };
      view.rerender(<DeferredAgentChangeStream />);
    },
  };
}

/** The network is back, and the file with it. */
async function fileComes() {
  shared.fileIsThere = true;
  act(() => void window.dispatchEvent(new Event('online')));
  await settle();
}

beforeEach(() => {
  shared.fileIsThere = false;
  shared.streams.length = 0;
  shared.accounts.length = 0;
});

it('asks again for a file that did not load, and leaves the page on its own clocks until then', async () => {
  const page = await open('alice');
  expect(shared.streams).toHaveLength(0);
  expect(page.isAgentPushLive()).toBe(false);

  await fileComes();
  expect(shared.streams).toHaveLength(1);
  act(() => shared.streams[0].onSync(true));
  expect(page.isAgentPushLive()).toBe(true);
});

it('starts the stream of the account that is signed in once the file is there', async () => {
  const page = await open('alice');
  page.signedInAs('bob');
  await fileComes();
  expect(shared.streams).toHaveLength(1);
  expect(new Set(shared.accounts)).toEqual(new Set(['bob']));
});

it('starts nothing for an account that signed out before the file was there', async () => {
  const page = await open('alice');
  page.signedInAs(null);
  await fileComes();
  expect(new Set(shared.accounts)).toEqual(new Set([undefined]));
  expect(shared.streams).toHaveLength(0);
});

it('judges the first reads by the age of the page when the stream comes late', async () => {
  const later = async (quietMs: number, status: number) => {
    shared.fileIsThere = false;
    shared.streams.length = 0;
    const page = await open('alice');
    const seen: boolean[] = [];
    page.onAgentRecordsChanged((change) => seen.push(change.resync));
    vi.stubGlobal('fetch', async () => new Response('{}', { status }));
    await page.fetchWithAuth('/v1/agent/projects');
    // Half a minute on the way.
    const age = performance.now() + 30_000;
    const clock = vi.spyOn(performance, 'now').mockReturnValue(age);
    await fileComes();
    act(() => shared.streams[0].onSync(true, age + quietMs));
    clock.mockRestore();
    await act(async () => new Promise((resolve) => setTimeout(resolve, page.PUSH_BATCH_MS + 50)));
    return seen;
  };
  // Nothing changed since the page was opened, and its read succeeded.
  expect(await later(1, 200)).toEqual([]);
  // Something may have changed while the file was on its way.
  expect(await later(-1, 200)).toEqual([true]);
  // The read failed long before the stream was there to say anything.
  expect(await later(1, 500)).toEqual([true]);
});
