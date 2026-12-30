// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { useEffect } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentJobApi, AgentJobUsageApi } from '@/lib/api/agents';
import { streamAgentChanges, type StreamAgentChangesOptions } from '@/lib/api/agentChanges';
import { deferred } from '@/test/deferred';

import {
  type AgentRecordsChange,
  isAgentPushLive,
  onAgentRecordsChanged,
  isOlderUsage,
  overlayPushed,
  PUSH_BATCH_MS,
  PUSH_LIVE_GRACE_MS,
  receiveHint,
  receiveJobChange,
  receiveSync,
  receiveThreadChange,
  resetAgentPush,
  useAgentChangeStream,
  useAgentPushLive,
} from './agentPush';

vi.mock('@/lib/api/agentChanges', () => ({ streamAgentChanges: vi.fn() }));

const JOB = {
  id: 'ajob_1',
  thread_id: 'athr_1',
  state: 'running',
  conversation_state: 'running',
  published_pr_url: null,
  title: 'Old title',
  title_source: 'fallback',
  revision: 3,
  thread_revision: 5,
} as AgentJobApi;

function collect(): AgentRecordsChange[] {
  const seen: AgentRecordsChange[] = [];
  onAgentRecordsChanged((change) => seen.push(change));
  return seen;
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.useFakeTimers();
  resetAgentPush();
});

afterEach(() => {
  resetAgentPush();
  vi.useRealTimers();
});

describe('pushed records', () => {
  it('delivers changes that land together as one batch', () => {
    const seen = collect();
    receiveJobChange({ id: 'ajob_1', thread_id: 'athr_1', revision: 4, state: 'succeeded' });
    receiveThreadChange({ id: 'athr_1', revision: 6, title: 'New title' });
    receiveSync();
    expect(seen).toEqual([]);

    vi.advanceTimersByTime(PUSH_BATCH_MS);

    expect(seen).toHaveLength(1);
    expect(seen[0].jobs.map((job) => job.id)).toEqual(['ajob_1']);
    expect(seen[0].threads.map((thread) => thread.id)).toEqual(['athr_1']);
    expect(seen[0].resync).toBe(true);
  });

  it('names usage, queue and question changes once per batch', () => {
    const seen = collect();
    receiveHint('usage', 'ajob_1');
    receiveHint('usage', 'ajob_1');
    receiveHint('queue', 'athr_1');
    receiveHint('queue', 'athr_1');
    receiveHint('question', 'athr_2');
    vi.advanceTimersByTime(PUSH_BATCH_MS);

    expect(seen).toHaveLength(1);
    expect(seen[0]).toMatchObject({
      usage: ['ajob_1'],
      queues: ['athr_1'],
      questionThreads: ['athr_2'],
      resync: false,
    });
  });

  it('keeps the newest usage sent for a job; a later bare hint asks for a read', () => {
    const seen = collect();
    const first = {
      runtime: { input_tokens: 1, output_tokens: 1, cache_read_tokens: null },
      version: '1',
    } as AgentJobUsageApi;
    const second = {
      runtime: { input_tokens: 2, output_tokens: 2, cache_read_tokens: null },
      version: '2',
    } as AgentJobUsageApi;
    receiveHint('usage', 'ajob_1', first);
    receiveHint('usage', 'ajob_1', second);
    receiveHint('usage', 'ajob_2', first);
    receiveHint('usage', 'ajob_2');
    vi.advanceTimersByTime(PUSH_BATCH_MS);

    expect(seen[0].usage).toEqual(['ajob_1', 'ajob_2']);
    expect(seen[0].usageValues).toEqual({ ajob_1: second });
  });

  it('drops a push that is not newer than one already held', () => {
    const seen = collect();
    receiveJobChange({ id: 'ajob_1', revision: 4, state: 'succeeded' });
    receiveJobChange({ id: 'ajob_1', revision: 4, state: 'succeeded' });
    receiveJobChange({ id: 'ajob_1', revision: 2, state: 'running' });
    vi.advanceTimersByTime(PUSH_BATCH_MS);

    expect(seen).toHaveLength(1);
    expect(seen[0].jobs).toEqual([{ id: 'ajob_1', revision: 4, state: 'succeeded' }]);
  });

  it('keeps a removal over anything that arrives after it', () => {
    const seen = collect();
    receiveThreadChange({ id: 'athr_1', deleted: true });
    receiveThreadChange({ id: 'athr_1', revision: 9, title: 'Too late' });
    vi.advanceTimersByTime(PUSH_BATCH_MS);

    expect(seen[0].threads).toEqual([{ id: 'athr_1', deleted: true }]);
  });

  it('names a conversation whose pushes moved only its activity time', () => {
    const seen = collect();
    const push = (revision: number, second: number, title = 'Title') =>
      receiveThreadChange({
        id: 'athr_1',
        revision,
        title,
        title_source: 'generated',
        pinned_at: null,
        archived_at: null,
        deleted_at: null,
        updated_at: `2026-12-03T10:00:${String(second).padStart(2, '0')}Z`,
      });
    const activityOnly = () => {
      vi.advanceTimersByTime(PUSH_BATCH_MS);
      return seen.at(-1)!.activityOnly;
    };

    // The first push has nothing to compare with.
    push(1, 0);
    expect(activityOnly()).toEqual([]);
    // A stored answer moves only the activity time.
    push(2, 5);
    push(3, 6);
    expect(activityOnly()).toEqual(['athr_1']);
    // A push whose activity time stayed is a change the push leaves out.
    push(4, 9, 'Renamed');
    expect(activityOnly()).toEqual([]);
    push(5, 9, 'Renamed');
    expect(activityOnly()).toEqual([]);
    push(6, 12, 'Renamed');
    push(7, 13, 'Renamed again');
    push(8, 14, 'Renamed again');
    expect(activityOnly()).toEqual([]);
    // After a gap the next push is compared with nothing.
    receiveSync();
    push(9, 20, 'Renamed again');
    expect(activityOnly()).toEqual([]);
    push(10, 21, 'Renamed again');
    expect(activityOnly()).toEqual(['athr_1']);
    receiveThreadChange({ id: 'athr_1', deleted: true });
    expect(activityOnly()).toEqual([]);
  });

  it('names no conversation whose goal was written, or whose push merged an answer with more', () => {
    const seen = collect();
    const push = (revision: number, second: number, goalRevision: number) =>
      receiveThreadChange({
        id: 'athr_1',
        revision,
        title: 'Title',
        title_source: 'generated',
        pinned_at: null,
        archived_at: null,
        deleted_at: null,
        updated_at: `2026-12-03T10:00:${String(second).padStart(2, '0')}Z`,
        goal_revision: goalRevision,
      });
    const activityOnly = () => {
      vi.advanceTimersByTime(PUSH_BATCH_MS);
      return seen.at(-1)!.activityOnly;
    };

    push(1, 0, 0);
    expect(activityOnly()).toEqual([]);
    push(2, 1, 0);
    expect(activityOnly()).toEqual(['athr_1']);
    // Setting, pausing or clearing a goal moves the activity time as an answer does.
    push(3, 2, 1);
    expect(activityOnly()).toEqual([]);
    push(4, 3, 1);
    expect(activityOnly()).toEqual(['athr_1']);
    // Two revisions on: an answer and a write the push leaves out went as one push.
    push(6, 4, 1);
    expect(activityOnly()).toEqual([]);
    push(7, 5, 1);
    expect(activityOnly()).toEqual(['athr_1']);
  });
});

describe('overlayPushed', () => {
  it('keeps newer pushed values over an API read that left before them', () => {
    receiveJobChange({
      id: 'ajob_1',
      thread_id: 'athr_1',
      revision: 4,
      state: 'running',
      conversation_state: 'running',
      published_pr_url: null,
    });
    receiveThreadChange({
      id: 'athr_1',
      revision: 6,
      title: 'New title',
      title_source: 'generated',
    });

    const read = { ...JOB, state: 'queued', conversation_state: 'queued' } as AgentJobApi;
    expect(overlayPushed(read)).toMatchObject({
      state: 'running',
      conversation_state: 'running',
      revision: 4,
      title: 'New title',
      title_source: 'generated',
      thread_revision: 6,
    });
  });

  it.each([true, false])('says whether the turn waits for a sign-in: %s', (waits) => {
    receiveJobChange({
      id: 'ajob_1',
      thread_id: 'athr_1',
      revision: 4,
      state: 'running',
      conversation_state: 'running',
      waiting_for_sign_in: waits,
      published_pr_url: null,
    });
    expect(overlayPushed({ ...JOB, waiting_for_sign_in: !waits }).waiting_for_sign_in).toBe(waits);
  });

  it('lays a pushed pull request link over a turn read as ended', () => {
    receiveJobChange({
      id: 'ajob_1',
      thread_id: 'athr_1',
      revision: 4,
      state: 'succeeded',
      conversation_state: 'idle',
      published_pr_url: 'https://example.test/pr/1',
    });

    const read = { ...JOB, state: 'succeeded', conversation_state: 'idle' } as AgentJobApi;
    expect(overlayPushed(read)).toMatchObject({
      published_pr_url: 'https://example.test/pr/1',
      revision: 4,
    });
  });

  it('never ends a turn the read still shows active; its own stream does', () => {
    receiveJobChange({
      id: 'ajob_1',
      thread_id: 'athr_1',
      revision: 4,
      state: 'succeeded',
      conversation_state: 'idle',
      published_pr_url: 'https://example.test/pr/1',
    });
    receiveThreadChange({ id: 'athr_1', revision: 6, title: 'New title' });

    expect(overlayPushed(JOB)).toMatchObject({
      state: 'running',
      conversation_state: 'running',
      published_pr_url: null,
      revision: 3,
      title: 'New title',
    });
  });

  it('leaves a read alone when it is as new as what was pushed', () => {
    receiveJobChange({ id: 'ajob_1', revision: 3, state: 'failed' });
    receiveThreadChange({ id: 'athr_1', revision: 5, title: 'Pushed' });

    expect(overlayPushed(JOB)).toBe(JOB);
  });
});

describe('isOlderUsage', () => {
  const at = (version: string | null) => ({ version }) as AgentJobUsageApi;

  it('orders two reads of a usage by their versions, and nothing without both', () => {
    expect(isOlderUsage(at('00000000000000000009.999998'), at('00000000000000000009.999999'))).toBe(
      true,
    );
    expect(isOlderUsage(at('00000000000000000010.999990'), at('00000000000000000009.999999'))).toBe(
      false,
    );
    expect(isOlderUsage(at('0001'), at('0001'))).toBe(false);
    expect(isOlderUsage(at(null), at('0002'))).toBe(false);
    expect(isOlderUsage(at('0001'), null)).toBe(false);
  });
});

describe('the tab stream', () => {
  /** Each value `live` takes in this tab, from the first render on. */
  function watchLive(): boolean[] {
    const seen: boolean[] = [];
    renderHook(() => {
      const live = useAgentPushLive();
      useEffect(() => {
        seen.push(live);
      }, [live]);
    });
    return seen;
  }

  function holdStream(result = new Promise<'aborted' | 'unavailable'>(() => undefined)) {
    let options!: StreamAgentChangesOptions;
    vi.mocked(streamAgentChanges).mockImplementation((opts) => {
      options = opts;
      return result;
    });
    const { unmount } = renderHook(() => useAgentChangeStream('user-1'));
    return { options, unmount };
  }

  it('goes live with hello, and stops with the page', () => {
    const seen = collect();
    const live = watchLive();
    const { options, unmount } = holdStream();
    expect(live).toEqual([false]);

    act(() => options.onSync(true));
    expect(live).toEqual([false, true]);
    act(() => vi.advanceTimersByTime(PUSH_BATCH_MS));
    expect(seen.at(-1)?.resync).toBe(true);

    unmount();
    expect(options.signal.aborted).toBe(true);
    expect(isAgentPushLive()).toBe(false);
  });

  it('resyncs at hello only when something may have changed since the page was opened', () => {
    const seen = collect();
    // Opened four seconds ago. A clock that stopped while the computer slept shows less.
    vi.spyOn(performance, 'now').mockReturnValue(1_000);
    vi.setSystemTime(performance.timeOrigin + 4_000);
    const { options } = holdStream();

    act(() => options.onSync(true, 4_001));
    expect(isAgentPushLive()).toBe(true);
    act(() => vi.advanceTimersByTime(PUSH_BATCH_MS));
    expect(seen).toEqual([]);

    vi.setSystemTime(performance.timeOrigin + 4_000);
    act(() => options.onSync(true, 4_000));
    act(() => vi.advanceTimersByTime(PUSH_BATCH_MS));
    expect(seen.map((change) => change.resync)).toEqual([true]);

    // A clock set back shows less too.
    vi.spyOn(performance, 'now').mockReturnValue(5_000);
    vi.setSystemTime(performance.timeOrigin);
    act(() => options.onSync(true, 4_001));
    act(() => vi.advanceTimersByTime(PUSH_BATCH_MS));
    expect(seen).toHaveLength(2);
    vi.mocked(performance.now).mockRestore();
  });

  it('stays live through a reconnect that says hello within the grace, and resyncs once', () => {
    const seen = collect();
    const live = watchLive();
    const { options } = holdStream();
    act(() => options.onSync(true));
    act(() => vi.advanceTimersByTime(PUSH_BATCH_MS));
    seen.length = 0;

    // The server ends the stream at its cap, and the tab is back a second later.
    act(() => options.onDisconnect());
    act(() => vi.advanceTimersByTime(1_000));
    expect(isAgentPushLive()).toBe(true);
    act(() => options.onSync(true));
    act(() => vi.advanceTimersByTime(PUSH_LIVE_GRACE_MS));

    expect(live).toEqual([false, true]);
    expect(seen.map((change) => change.resync)).toEqual([true]);
  });

  it('stops being live once, when the stream is still down at the end of the grace', () => {
    const live = watchLive();
    const { options } = holdStream();
    act(() => options.onSync(true));

    act(() => options.onDisconnect());
    // Retries that fail within the grace do not extend it.
    act(() => vi.advanceTimersByTime(1_000));
    act(() => options.onDisconnect());
    act(() => vi.advanceTimersByTime(2_000));
    act(() => options.onDisconnect());
    act(() => vi.advanceTimersByTime(PUSH_LIVE_GRACE_MS - 3_000 - 1));
    expect(isAgentPushLive()).toBe(true);
    act(() => vi.advanceTimersByTime(1));
    expect(live).toEqual([false, true, false]);

    act(() => options.onDisconnect());
    act(() => vi.advanceTimersByTime(2 * PUSH_LIVE_GRACE_MS));
    expect(live).toEqual([false, true, false]);
    act(() => options.onSync(true));
    expect(live).toEqual([false, true, false, true]);
  });

  it('stops being live at once when hello says nothing is pushed, or the stream gives up', async () => {
    const live = watchLive();
    const held = deferred<'unavailable'>();
    const { options } = holdStream(held.promise);
    act(() => options.onSync(true));

    act(() => options.onDisconnect());
    act(() => options.onSync(false));
    expect(live).toEqual([false, true, false]);

    act(() => options.onSync(true));
    act(() => options.onDisconnect());
    await act(async () => held.resolve('unavailable'));
    expect(live).toEqual([false, true, false, true, false]);
    act(() => vi.advanceTimersByTime(PUSH_BATCH_MS));
    expect(vi.getTimerCount()).toBe(0);
  });

  it('leaves no timer when the page ends during the grace', () => {
    const { options, unmount } = holdStream();
    act(() => options.onSync(true));
    act(() => vi.advanceTimersByTime(PUSH_BATCH_MS));
    act(() => options.onDisconnect());
    expect(vi.getTimerCount()).toBe(1);

    unmount();
    expect(vi.getTimerCount()).toBe(0);
    expect(isAgentPushLive()).toBe(false);
  });

  it('holds nothing without a signed-in owner', () => {
    renderHook(() => useAgentChangeStream(undefined));
    expect(streamAgentChanges).not.toHaveBeenCalled();
  });
});
