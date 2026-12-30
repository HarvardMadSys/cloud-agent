// @vitest-environment jsdom
// Each tab is a separate instance of the agents modules, sharing Web Locks and BroadcastChannel
// (`@/test/browserTabs`).
import { act, render } from '@testing-library/react';
import { type ComponentType, useEffect } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type {
  AgentJobChangeApi,
  AgentThreadChangeApi,
  StreamAgentChangesOptions,
} from '@/lib/api/agentChanges';
import type { AgentNotificationJobApi } from '@/lib/api/agents';
import { FakeBroadcastChannel, FakeLocks } from '@/test/browserTabs';

const shared = vi.hoisted(() => ({
  streams: [] as Array<StreamAgentChangesOptions & { user?: string }>,
  open: 0,
  /** The stream says hello only when the test does. */
  heldHello: false,
  shown: [] as string[],
  list: vi.fn(),
  get: vi.fn(),
  questions: vi.fn(),
}));

vi.mock('@/lib/api/agentChanges', () => ({
  streamAgentChanges: (opts: StreamAgentChangesOptions) => {
    shared.streams.push(opts);
    shared.open += 1;
    if (!shared.heldHello) queueMicrotask(() => opts.onSync(true));
    return new Promise((resolve) =>
      opts.signal.addEventListener(
        'abort',
        () => {
          shared.open -= 1;
          resolve('aborted');
        },
        { once: true },
      ),
    );
  },
}));
vi.mock('@/lib/api/agents', () => ({
  getAgentJob: shared.get,
  getAgentNotificationState: shared.list,
}));
vi.mock('@/lib/api/questions', () => ({ listThreadQuestions: shared.questions }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: () => undefined }) }));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'owner' } } }),
  useT: () => (key: string) => key,
}));
vi.mock('./notificationPreferences', () => ({
  NOTIFICATION_PERMISSION_EVENT: 'agent:notification-permission',
  useNotificationPreferences: () => [{ enabled: true, questions: true, turns: true }],
}));

class FakeNotification {
  static permission = 'granted';
  onclose: (() => void) | null = null;
  onclick: (() => void) | null = null;
  constructor(_title: string, options: { tag: string }) {
    shared.shown.push(options.tag);
  }
  close() {}
}

/** The owner's turns as the notification-state feed serves them, with a change log. */
const server = {
  jobs: new Map<string, AgentNotificationJobApi>(),
  log: [] as string[],
  add(id: string) {
    server.jobs.set(id, {
      id,
      thread_id: `thread-${id}`,
      title: `Task ${id}`,
      thread_revision: 1,
      repo: null,
      state: 'running',
      current_attempt_id: 10,
      turn_no: 1,
      revision: 1,
      cancel_requested: false,
      finished_at: null,
      updated_at: null,
    });
  },
  finish(id: string) {
    const job = server.jobs.get(id)!;
    const now = new Date().toISOString();
    server.jobs.set(id, {
      ...job,
      state: 'succeeded',
      revision: job.revision + 1,
      finished_at: now,
      updated_at: now,
    });
    server.log.push(id);
  },
  /** The bootstrap serves the live turns; a cursor serves what changed after it. */
  read(cursor?: string) {
    const after = cursor ? Number(cursor.slice(1)) : undefined;
    const changed = new Set(server.log.slice(after));
    const jobs = [...server.jobs.values()].filter((job) =>
      after === undefined ? job.state === 'running' : changed.has(job.id),
    );
    return {
      mode: after === undefined ? 'snapshot' : 'delta',
      jobs,
      threads: [],
      deleted_job_ids: [],
      deleted_thread_ids: [],
      observed_at: new Date().toISOString(),
      next_cursor: null,
      change_cursor: `c${server.log.length}`,
      reset_required: false,
    };
  },
};

let locks: FakeLocks;
const tabs = new Map<string, { unmount: () => void; push: typeof import('./agentPush') }>();
const probes: Array<() => void> = [];

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-12-03T10:00:00Z'));
  locks = new FakeLocks();
  FakeBroadcastChannel.reset();
  vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);
  vi.stubGlobal('Notification', FakeNotification);
  localStorage.clear();
  shared.streams.length = 0;
  shared.open = 0;
  shared.heldHello = false;
  shared.shown.length = 0;
  server.jobs.clear();
  server.log.length = 0;
  shared.list.mockReset().mockImplementation(async (cursor?: string) => server.read(cursor));
  shared.get.mockReset().mockImplementation(async (id: string) => server.jobs.get(id));
  shared.questions.mockReset().mockImplementation(async (threadId: string) => ({
    job_id: threadId.replace('thread-', ''),
    attempt_id: 10,
    questions: [],
  }));
});
afterEach(() => {
  for (const unmount of probes.splice(0)) act(() => unmount());
  for (const tab of tabs.values()) act(() => tab.unmount());
  tabs.clear();
  Reflect.deleteProperty(navigator, 'locks');
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

/** Let messages, lock grants and effects run, without any time passing. */
async function settle() {
  await act(async () => vi.advanceTimersByTimeAsync(0));
}

/** Open a tab: a fresh instance of the modules, with its own view of the locks. */
async function openTab(name: string, user: string | null = 'owner', withLocks = true) {
  vi.resetModules();
  if (withLocks)
    Object.defineProperty(navigator, 'locks', { value: locks.facade(name), configurable: true });
  else Reflect.deleteProperty(navigator, 'locks');
  const push = await import('./agentPush');
  const { AgentNotifications } = (await import('./AgentNotifications')) as {
    AgentNotifications: ComponentType;
  };
  function Tab() {
    push.useAgentChangeStream(user ?? undefined);
    return user === 'owner' ? <AgentNotifications /> : null;
  }
  let unmount!: () => void;
  await act(async () => {
    unmount = render(<Tab />).unmount;
  });
  tabs.set(name, { unmount, push });
  await settle();
  return push;
}

async function closeTab(name: string) {
  act(() => tabs.get(name)!.unmount());
  tabs.delete(name);
  await settle();
}

function heard(name: string): string[] {
  const ids: string[] = [];
  tabs.get(name)!.push.onAgentRecordsChanged((change) => {
    ids.push(...change.threads.map((thread) => thread.id));
  });
  return ids;
}

function watchLive(name: string): boolean[] {
  const { push } = tabs.get(name)!;
  const seen: boolean[] = [];
  function Probe() {
    const live = push.useAgentPushLive();
    useEffect(() => {
      seen.push(live);
    }, [live]);
    return null;
  }
  act(() => {
    probes.push(render(<Probe />).unmount);
  });
  return seen;
}

const renamed = (id: string): AgentThreadChangeApi => ({ id, revision: 2, title: 'Renamed' });

const pushed = (id: string, revision: number): AgentJobChangeApi => ({
  id,
  revision,
  state: 'succeeded',
});

describe('one tab per account does the account-wide work', () => {
  it('holds one stream and one notification watcher for three tabs, and relays the stream', async () => {
    server.add('a');
    server.add('b');
    const first = await openTab('tab-1');
    await openTab('tab-2');
    const third = await openTab('tab-3');

    expect(shared.streams).toHaveLength(1);
    expect(shared.open).toBe(1);
    expect(locks.holder('cloud-agent:agents-leader:owner')).toBe('tab-1');
    expect(shared.list.mock.calls).toEqual([[undefined]]);
    expect(shared.questions).toHaveBeenCalledTimes(2);
    expect(first.isAgentPushLive()).toBe(true);
    expect(third.isAgentPushLive()).toBe(true);

    const toFirst = heard('tab-1');
    const toThird = heard('tab-3');
    await act(async () => {
      shared.streams[0].onThread(renamed('thread-a'));
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(toFirst).toEqual(['thread-a']);
    expect(toThird).toEqual(['thread-a']);

    // Seventy seconds hold one state read and five question reads for each
    // running conversation: one tab's worth, not three.
    shared.list.mockClear();
    shared.questions.mockClear();
    await act(async () => vi.advanceTimersByTimeAsync(70_000));
    expect(shared.list).toHaveBeenCalledTimes(1);
    expect(shared.questions).toHaveBeenCalledTimes(10);
  });

  it('keeps every tab live through a routine reconnect, and tells them all once the grace runs out', async () => {
    const first = await openTab('tab-1');
    const second = await openTab('tab-2');
    const live = watchLive('tab-2');
    const stream = shared.streams[0];
    const grace = first.PUSH_LIVE_GRACE_MS;

    // The server ends the stream at its cap, and the leading tab is back a second later.
    act(() => stream.onDisconnect());
    await act(async () => vi.advanceTimersByTimeAsync(1_000));
    act(() => stream.onSync(true));
    await act(async () => vi.advanceTimersByTimeAsync(grace));
    expect(live).toEqual([true]);
    expect(first.isAgentPushLive()).toBe(true);

    act(() => stream.onDisconnect());
    await act(async () => vi.advanceTimersByTimeAsync(2_000));
    const third = await openTab('tab-3');
    expect(third.isAgentPushLive()).toBe(true);
    await act(async () => vi.advanceTimersByTimeAsync(grace - 2_000));
    expect([first, second, third].map((tab) => tab.isAgentPushLive())).toEqual([
      false,
      false,
      false,
    ]);
    expect(live).toEqual([true, false]);
  });

  it('relays the quiet time, so each tab decides by its own age whether to read again', async () => {
    shared.heldHello = true;
    const tabs = [await openTab('tab-1'), await openTab('tab-2')];
    await act(async () => vi.advanceTimersByTimeAsync(1_000));
    const resyncs = tabs.map((tab) => {
      const seen: boolean[] = [];
      tab.onAgentRecordsChanged((change) => seen.push(change.resync));
      return seen;
    });

    act(() => shared.streams[0].onSync(true, Number.MAX_SAFE_INTEGER));
    await act(async () => vi.advanceTimersByTimeAsync(1_000));
    expect(resyncs).toEqual([[], []]);

    // Later the pages are no longer opening.
    act(() => shared.streams[0].onSync(true, Number.MAX_SAFE_INTEGER));
    await act(async () => vi.advanceTimersByTimeAsync(1_000));
    expect(resyncs).toEqual([[true], [true]]);
  });

  it('hands the work to a waiting tab as soon as the leading tab closes or crashes', async () => {
    server.add('a');
    await openTab('tab-1');
    const second = await openTab('tab-2');
    await openTab('tab-3');

    await closeTab('tab-1');
    expect(locks.holder('cloud-agent:agents-leader:owner')).toBe('tab-2');
    expect(shared.streams).toHaveLength(2);
    expect(shared.open).toBe(1);
    expect(second.isAgentPushLive()).toBe(true);
    expect(shared.list.mock.calls.filter(([cursor]) => cursor === undefined)).toHaveLength(2);

    // A crash runs none of the tab's own clean-up: the browser frees its lock.
    locks.crash('tab-2');
    await settle();
    expect(locks.holder('cloud-agent:agents-leader:owner')).toBe('tab-3');
    expect(shared.streams).toHaveLength(3);
  });

  it('notifies a turn that finished while no tab watched once, and not one already notified', async () => {
    server.add('a');
    server.add('b');
    await openTab('tab-1');
    await openTab('tab-2');

    await act(async () => vi.advanceTimersByTimeAsync(1_000));
    server.finish('a');
    await act(async () => {
      shared.streams[0].onJob(pushed('a', 2));
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(shared.shown).toEqual([JSON.stringify(['turn', 'a', 10])]);

    await act(async () => vi.advanceTimersByTimeAsync(1_000));
    server.finish('b');
    await act(async () => vi.advanceTimersByTimeAsync(1_000));
    await closeTab('tab-1');

    // The next tab reads on from where the first had read to: both turns
    // again, of which only the second is new.
    expect(shared.list.mock.calls.slice(-2)).toEqual([[undefined], ['c0']]);
    expect(shared.shown).toEqual([
      JSON.stringify(['turn', 'a', 10]),
      JSON.stringify(['turn', 'b', 10]),
    ]);
    await act(async () => vi.advanceTimersByTimeAsync(120_000));
    expect(shared.shown).toHaveLength(2);
  });

  it('keeps each account to its own tabs, and a tab with no account out of both', async () => {
    await openTab('tab-1', 'owner');
    await openTab('tab-2', 'other');
    await openTab('tab-3', 'owner');
    await openTab('tab-4', null);

    expect(shared.streams).toHaveLength(2);
    expect(locks.holder('cloud-agent:agents-leader:owner')).toBe('tab-1');
    expect(locks.holder('cloud-agent:agents-leader:other')).toBe('tab-2');
    expect(FakeBroadcastChannel.names().sort()).toEqual([
      'cloud-agent:agents-account:other',
      'cloud-agent:agents-account:owner',
    ]);
    expect(FakeBroadcastChannel.count('cloud-agent:agents-account:owner')).toBe(2);
    expect(FakeBroadcastChannel.count('cloud-agent:agents-account:other')).toBe(1);

    const toOther = heard('tab-2');
    const toOwner = heard('tab-3');
    await act(async () => {
      shared.streams[0].onThread(renamed('owner-thread'));
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(toOwner).toEqual(['owner-thread']);
    expect(toOther).toEqual([]);
  });

  it('keeps every tab doing its own work where the browser has no Web Locks', async () => {
    server.add('a');
    await openTab('tab-1', 'owner', false);
    await openTab('tab-2', 'owner', false);
    await openTab('tab-3', 'owner', false);

    expect(shared.streams).toHaveLength(3);
    expect(shared.list.mock.calls).toEqual([[undefined], [undefined], [undefined]]);
  });
});
