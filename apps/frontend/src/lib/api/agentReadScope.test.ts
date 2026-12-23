import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { deferred } from '@/test/deferred';
import {
  getAgentJob,
  getAgentJobThread,
  listAgentThreadEvents,
  type AgentJobApi,
  type AgentJobUsageApi,
  type AgentThreadApi,
} from './agents';
import { createAgentReadScope, PREFETCH_FRESH_MS } from './agentReadScope';

vi.mock('./agents', () => ({
  getAgentJob: vi.fn(),
  getAgentJobThread: vi.fn(),
  listAgentThreadEvents: vi.fn(),
}));

const JOB = { id: 'job-a' } as AgentJobApi;
const LIVE = { live: () => true };

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(listAgentThreadEvents).mockResolvedValue({ events: [], next_cursor: 0 });
});
afterEach(() => vi.useRealTimers());

describe('owner-scoped pending reads', () => {
  it('joins a job read while pending and asks again after settlement', async () => {
    const held = deferred<AgentJobApi>();
    vi.mocked(getAgentJob).mockReturnValueOnce(held.promise).mockResolvedValue(JOB);
    const reads = createAgentReadScope();
    const sidebar = reads.getAgentJob('job-a');
    const page = reads.getAgentJob('job-a');
    expect(getAgentJob).toHaveBeenCalledOnce();
    held.resolve(JOB);
    expect(await sidebar).toBe(JOB);
    expect(await page).toBe(JOB);
    await reads.getAgentJob('job-a');
    expect(getAgentJob).toHaveBeenCalledTimes(2);
  });

  it('joins a thread read without retaining even a missing-thread result', async () => {
    const held = deferred<AgentThreadApi | null>();
    vi.mocked(getAgentJobThread).mockReturnValueOnce(held.promise).mockResolvedValue(null);
    const reads = createAgentReadScope();
    const sidebar = reads.getAgentJobThread('job-a');
    const page = reads.getAgentJobThread('job-a');
    expect(getAgentJobThread).toHaveBeenCalledOnce();
    held.resolve(null);
    expect(await sidebar).toBeNull();
    expect(await page).toBeNull();
    await reads.getAgentJobThread('job-a');
    expect(getAgentJobThread).toHaveBeenCalledTimes(2);
  });

  it('coalesces matching history pages and invalidates only that job', async () => {
    const held = deferred<AgentThreadApi | null>();
    vi.mocked(getAgentJobThread).mockReturnValue(held.promise);
    const reads = createAgentReadScope();
    const anchor = reads.getAgentJobThread('job-a', { anchor: true });
    expect(reads.getAgentJobThread('job-a', { anchor: true })).toBe(anchor);
    const older = reads.getAgentJobThread('job-a', { cursor: 'older' });
    const other = reads.getAgentJobThread('job-b', { anchor: true });
    expect(getAgentJobThread).toHaveBeenCalledTimes(3);
    reads.invalidate('job-a');
    reads.getAgentJobThread('job-a', { anchor: true });
    reads.getAgentJobThread('job-a', { cursor: 'older' });
    expect(reads.getAgentJobThread('job-b', { anchor: true })).toBe(other);
    expect(getAgentJobThread).toHaveBeenCalledTimes(5);
    held.resolve(null);
    await Promise.all([anchor, older, other]);
  });

  it('lets both readers see an error and allows the next read to retry', async () => {
    const held = deferred<AgentJobApi>();
    vi.mocked(getAgentJob).mockReturnValueOnce(held.promise).mockResolvedValue(JOB);
    const reads = createAgentReadScope();
    const sidebar = expect(reads.getAgentJob('job-a')).rejects.toThrow('offline');
    const page = expect(reads.getAgentJob('job-a')).rejects.toThrow('offline');
    held.reject(new Error('offline'));
    await Promise.all([sidebar, page]);
    expect(await reads.getAgentJob('job-a')).toBe(JOB);
    expect(getAgentJob).toHaveBeenCalledTimes(2);
  });

  it('keeps distinct job ids and owner scopes independent', async () => {
    const held = deferred<AgentJobApi>();
    vi.mocked(getAgentJob).mockReturnValue(held.promise);
    const alice = createAgentReadScope();
    const bob = createAgentReadScope();
    alice.getAgentJob('job-a');
    alice.getAgentJob('job-b');
    bob.getAgentJob('job-a');
    expect(vi.mocked(getAgentJob).mock.calls).toEqual([['job-a'], ['job-b'], ['job-a']]);
    held.resolve(JOB);
    await held.promise;
  });

  it('starts a fresh read on invalidation and protects it from older cleanup', async () => {
    const old = deferred<AgentJobApi>();
    const fresh = deferred<AgentJobApi>();
    vi.mocked(getAgentJob).mockReturnValueOnce(old.promise).mockReturnValueOnce(fresh.promise);
    const reads = createAgentReadScope();
    const first = reads.getAgentJob('job-a');
    reads.invalidate('job-a');
    const second = reads.getAgentJob('job-a');
    expect(getAgentJob).toHaveBeenCalledTimes(2);
    old.resolve(JOB);
    await first;
    expect(reads.getAgentJob('job-a')).toBe(second);
    expect(getAgentJob).toHaveBeenCalledTimes(2);
    fresh.resolve(JOB);
    await second;
  });
});

describe('reads ahead of an opening', () => {
  const THREAD = { thread_id: 'thread-a', jobs: [], messages: [] } as unknown as AgentThreadApi;

  const nextTask = () => new Promise((done) => setTimeout(done, 0));

  it('answers the opening that follows from the read made ahead, settled or not', async () => {
    vi.mocked(getAgentJob).mockResolvedValue(JOB);
    vi.mocked(getAgentJobThread).mockResolvedValue(THREAD);
    const reads = createAgentReadScope(LIVE);
    reads.prefetch('job-a');
    expect(getAgentJob).toHaveBeenCalledOnce();
    expect(getAgentJobThread).toHaveBeenCalledWith('job-a', { anchor: true });
    expect(await reads.getAgentJob('job-a')).toBe(JOB);
    expect(await reads.getAgentJobThread('job-a', { anchor: true })).toBe(THREAD);
    expect(getAgentJob).toHaveBeenCalledOnce();
    expect(getAgentJobThread).toHaveBeenCalledOnce();

    await nextTask();
    reads.prefetch('job-a');
    // As after a mouse rested on the row.
    const opening = await Promise.all([
      reads.getAgentJob('job-a'),
      reads.getAgentJobThread('job-a', { anchor: true }),
      reads.getAgentJob('job-a'),
      reads.getAgentJobThread('job-a', { anchor: true }),
    ]);
    expect(opening).toEqual([JOB, THREAD, JOB, THREAD]);
    expect(getAgentJob).toHaveBeenCalledTimes(2);
    expect(getAgentJobThread).toHaveBeenCalledTimes(2);
  });

  it('answers one opening: a later read of the task asks again', async () => {
    vi.mocked(getAgentJob).mockResolvedValue(JOB);
    vi.mocked(getAgentJobThread).mockResolvedValue(THREAD);
    const reads = createAgentReadScope(LIVE);
    reads.prefetch('job-a');
    await nextTask();
    await reads.getAgentJob('job-a');
    await reads.getAgentJobThread('job-a', { anchor: true });
    await nextTask();
    await reads.getAgentJob('job-a');
    await reads.getAgentJobThread('job-a', { anchor: true });
    expect(getAgentJob).toHaveBeenCalledTimes(2);
    expect(getAgentJobThread).toHaveBeenCalledTimes(2);
  });

  it('answers from a read made before the click, once answered, only while the change stream is live', async () => {
    let live = true;
    vi.mocked(getAgentJob).mockResolvedValue(JOB);
    vi.mocked(getAgentJobThread).mockResolvedValue(THREAD);
    const reads = createAgentReadScope({ live: () => live });
    reads.prefetch('job-a');
    await nextTask();
    live = false;
    reads.prefetch('job-a', { opening: true });
    expect(getAgentJob).toHaveBeenCalledTimes(2);
    expect(getAgentJobThread).toHaveBeenCalledTimes(2);
    await nextTask();
    await reads.getAgentJob('job-a');
    await reads.getAgentJobThread('job-a', { anchor: true });
    expect(getAgentJob).toHaveBeenCalledTimes(2);
    expect(getAgentJobThread).toHaveBeenCalledTimes(2);

    reads.prefetch('job-b');
    await nextTask();
    await reads.getAgentJob('job-b');
    expect(vi.mocked(getAgentJob).mock.calls).toEqual([['job-a'], ['job-a'], ['job-b'], ['job-b']]);
  });

  it('lets a read made ahead and still pending at the click serve the open', async () => {
    const job = deferred<AgentJobApi>();
    vi.mocked(getAgentJob).mockReturnValueOnce(job.promise).mockResolvedValue(JOB);
    vi.mocked(getAgentJobThread).mockResolvedValue(THREAD);
    const reads = createAgentReadScope();
    reads.prefetch('job-a');
    reads.prefetch('job-a', { opening: true });
    job.resolve(JOB);
    await nextTask();
    expect(await reads.getAgentJob('job-a')).toBe(JOB);
    expect(getAgentJob).toHaveBeenCalledOnce();
  });

  it('reads ahead once while that read is fresh, and asks again after', async () => {
    vi.useFakeTimers();
    vi.mocked(getAgentJob).mockResolvedValue(JOB);
    vi.mocked(getAgentJobThread).mockResolvedValue(THREAD);
    const reads = createAgentReadScope(LIVE);
    reads.prefetch('job-a');
    await vi.advanceTimersByTimeAsync(PREFETCH_FRESH_MS - 1);
    reads.prefetch('job-a');
    expect(getAgentJob).toHaveBeenCalledOnce();
    await vi.advanceTimersByTimeAsync(1);
    await reads.getAgentJob('job-a');
    expect(getAgentJob).toHaveBeenCalledTimes(2);
    reads.prefetch('job-a');
    expect(getAgentJobThread).toHaveBeenCalledTimes(2);
  });

  it('serves only the page a conversation opens on, not older or newer pages', async () => {
    vi.mocked(getAgentJob).mockResolvedValue(JOB);
    vi.mocked(getAgentJobThread).mockResolvedValue(THREAD);
    const reads = createAgentReadScope(LIVE);
    reads.prefetch('job-a');
    await reads.getAgentJobThread('job-a', { cursor: 'older' });
    await reads.getAgentJobThread('job-a', { after: 'tail' });
    await reads.getAgentJobThread('job-a');
    expect(getAgentJobThread).toHaveBeenCalledTimes(4);
  });

  it('drops the read made ahead when the owner or a reload invalidates', async () => {
    vi.mocked(getAgentJob).mockResolvedValue(JOB);
    vi.mocked(getAgentJobThread).mockResolvedValue(THREAD);
    const reads = createAgentReadScope(LIVE);
    reads.prefetch('job-a');
    reads.prefetch('job-b');
    reads.invalidate('job-a');
    await reads.getAgentJob('job-a');
    await reads.getAgentJobThread('job-a', { anchor: true });
    await reads.getAgentJob('job-b');
    expect(vi.mocked(getAgentJob).mock.calls).toEqual([['job-a'], ['job-b'], ['job-a']]);
    expect(getAgentJobThread).toHaveBeenCalledTimes(3);
    reads.invalidate();
    await reads.getAgentJob('job-b');
    expect(getAgentJob).toHaveBeenCalledTimes(4);
  });

  it('keeps no failed read made ahead: the opening asks again', async () => {
    vi.mocked(getAgentJob).mockRejectedValueOnce(new Error('offline')).mockResolvedValue(JOB);
    vi.mocked(getAgentJobThread).mockResolvedValue(THREAD);
    const reads = createAgentReadScope();
    reads.prefetch('job-a');
    await expect(reads.getAgentJob('job-a')).rejects.toThrow('offline');
    expect(await reads.getAgentJob('job-a')).toBe(JOB);
    expect(getAgentJob).toHaveBeenCalledTimes(2);
  });

  it('keeps reads ahead within their owner scope', async () => {
    vi.mocked(getAgentJob).mockResolvedValue(JOB);
    vi.mocked(getAgentJobThread).mockResolvedValue(THREAD);
    const alice = createAgentReadScope();
    const bob = createAgentReadScope();
    alice.prefetch('job-a');
    await alice.getAgentJob('job-a');
    await bob.getAgentJob('job-a');
    expect(getAgentJob).toHaveBeenCalledTimes(2);
  });
});

describe('owner-scoped usage snapshots', () => {
  const USAGE = {
    runtime: { input_tokens: 1, output_tokens: 1, cache_read_tokens: null },
  } as AgentJobUsageApi;

  it('keeps one snapshot per job and answers nothing before one is kept', () => {
    const reads = createAgentReadScope();
    expect(reads.getUsage('job-a')).toBeUndefined();
    reads.setUsage('job-a', null);
    expect(reads.getUsage('job-a')).toBeNull();
    reads.setUsage('job-a', USAGE);
    expect(reads.getUsage('job-a')).toBe(USAGE);
    expect(reads.getUsage('job-b')).toBeUndefined();
  });

  it('never shares a snapshot across owner scopes', () => {
    const alice = createAgentReadScope();
    const bob = createAgentReadScope();
    alice.setUsage('job-a', USAGE);
    expect(bob.getUsage('job-a')).toBeUndefined();
    bob.setUsage('job-a', null);
    expect(alice.getUsage('job-a')).toBe(USAGE);
  });
});

describe('the events read ahead', () => {
  const page = { events: [], next_cursor: 7 };
  const settle = () => new Promise((resolve) => setTimeout(resolve));
  function serveRow(row = JOB) {
    vi.mocked(getAgentJob).mockResolvedValue(row);
    vi.mocked(getAgentJobThread).mockResolvedValue(null);
    vi.mocked(listAgentThreadEvents).mockResolvedValue(page);
    return row;
  }

  it('are read once the row has answered, and serve the open that takes that row, once', async () => {
    const held = deferred<AgentJobApi>();
    serveRow();
    vi.mocked(getAgentJob).mockReturnValue(held.promise);
    const reads = createAgentReadScope(LIVE);
    reads.prefetch('job-a');
    await settle();
    // Before the row says whether the turn has ended, its events may not be all of them.
    expect(listAgentThreadEvents).not.toHaveBeenCalled();
    held.resolve(JOB);
    await settle();
    expect(listAgentThreadEvents).toHaveBeenCalledExactlyOnceWith('job-a', 0);

    const row = await reads.getAgentJob('job-a');
    // Another read of the row, or of another part of the log.
    expect(reads.takeEvents({ ...row }, 0)).toBeUndefined();
    expect(reads.takeEvents(row, 5)).toBeUndefined();
    expect(await reads.takeEvents(row, 0)).toBe(page);
    expect(reads.takeEvents(row, 0)).toBeUndefined();
  });

  it('are not read for a pointer that has left, unless the task is opened', async () => {
    serveRow();
    const reads = createAgentReadScope(LIVE);
    const left = new AbortController();
    reads.prefetch('job-a', { signal: left.signal });
    left.abort();
    await settle();
    expect(listAgentThreadEvents).not.toHaveBeenCalled();

    const opened = new AbortController();
    reads.prefetch('job-b', { signal: opened.signal });
    opened.abort();
    reads.prefetch('job-b', { opening: true });
    await settle();
    expect(listAgentThreadEvents).toHaveBeenCalledExactlyOnceWith('job-b', 0);
  });

  it('are asked for beside the row only where they are not being read already', async () => {
    const row = serveRow();
    const reads = createAgentReadScope(LIVE);
    const { signal } = new AbortController();
    expect(await reads.readEventsEarly('job-a', signal)).toBe(page);
    expect(listAgentThreadEvents).toHaveBeenCalledExactlyOnceWith('job-a', 0, signal);

    reads.prefetch('job-a');
    await settle();
    vi.mocked(listAgentThreadEvents).mockClear();
    expect(reads.readEventsEarly('job-a', signal)).toBeUndefined();
    expect(listAgentThreadEvents).not.toHaveBeenCalled();
    expect(await reads.takeEvents(row, 0)).toBe(page);

    // Its failure is no failure of the page, which reads them after the row in any case.
    vi.mocked(listAgentThreadEvents).mockRejectedValueOnce(new Error('offline'));
    expect(await reads.readEventsEarly('job-b', signal)).toBeUndefined();
  });

  it('are asked for once by a click whose page opens before the row has answered', async () => {
    const held = deferred<AgentJobApi>();
    const row = serveRow();
    vi.mocked(getAgentJob).mockReturnValue(held.promise);
    const reads = createAgentReadScope(LIVE);
    reads.prefetch('job-a', { opening: true });
    const early = reads.readEventsEarly('job-a', new AbortController().signal);
    const taken = reads.getAgentJob('job-a');
    await settle();
    held.resolve(row);
    expect(await taken).toBe(row);
    await settle();
    expect(listAgentThreadEvents).toHaveBeenCalledOnce();
    expect(await early).toBe(page);
  });

  it('are read only once they are asked for', async () => {
    serveRow();
    const reads = createAgentReadScope(LIVE);
    reads.prefetch('job-a', { events: false });
    await settle();
    expect(listAgentThreadEvents).not.toHaveBeenCalled();
    reads.prefetch('job-a');
    await settle();
    expect(getAgentJob).toHaveBeenCalledOnce();
    expect(listAgentThreadEvents).toHaveBeenCalledExactlyOnceWith('job-a', 0);
  });

  it('are read for the conversation wanted last alone', async () => {
    serveRow();
    const reads = createAgentReadScope(LIVE);
    reads.prefetch('job-a');
    reads.prefetch('job-b');
    await settle();
    expect(listAgentThreadEvents).toHaveBeenCalledExactlyOnceWith('job-b', 0);
  });

  it('are not read on hover while no pushes would say that they are out of date', async () => {
    serveRow();
    const reads = createAgentReadScope();
    reads.prefetch('job-a');
    await settle();
    expect(listAgentThreadEvents).not.toHaveBeenCalled();
  });

  it('are dropped by a change, a failure, and once they are old', async () => {
    const row = serveRow();
    const reads = createAgentReadScope(LIVE);
    reads.prefetch('job-a');
    await settle();
    reads.invalidate('job-b');
    reads.invalidate('job-a');
    expect(reads.takeEvents(row, 0)).toBeUndefined();

    vi.mocked(listAgentThreadEvents).mockRejectedValueOnce(new Error('offline'));
    reads.prefetch('job-a');
    await settle();
    expect(reads.takeEvents(row, 0)).toBeUndefined();

    vi.useFakeTimers();
    reads.invalidate();
    reads.prefetch('job-a');
    await vi.advanceTimersByTimeAsync(PREFETCH_FRESH_MS);
    expect(listAgentThreadEvents).toHaveBeenCalledTimes(3);
    expect(reads.takeEvents(row, 0)).toBeUndefined();
  });
});

describe('a task shown before', () => {
  function shownBefore() {
    vi.mocked(getAgentJob).mockResolvedValue(JOB);
    vi.mocked(getAgentJobThread).mockResolvedValue(null);
    const reads = createAgentReadScope(LIVE);
    reads.shownTasks.keep({
      job: { ...JOB, thread_id: 'thread-a' },
      thread: { thread_id: 'thread-a', jobs: [], messages: [], sync_cursor: 'then' } as never,
      events: [],
      after: 41,
      ended: true,
      prompts: new Map(),
    });
    return reads;
  }

  it('is read ahead at a turn that started since as its page reads it', async () => {
    const reads = shownBefore();
    reads.shownTasks.addTurn('thread-a', 'job-a2');
    reads.prefetch('job-a2');
    await new Promise((resolve) => setTimeout(resolve));
    expect(getAgentJobThread).toHaveBeenCalledExactlyOnceWith('job-a2', { anchor: true });
    expect(listAgentThreadEvents).toHaveBeenCalledExactlyOnceWith('job-a2', 41);
  });

  it('is read ahead from where it was left', async () => {
    const reads = shownBefore();
    reads.prefetch('job-a');
    await new Promise((resolve) => setTimeout(resolve));
    expect(getAgentJobThread).toHaveBeenCalledExactlyOnceWith('job-a', { after: 'then' });
    expect(listAgentThreadEvents).toHaveBeenCalledExactlyOnceWith('job-a', 41);
    // What changed makes reads stale; the copy is read again behind the page anyway.
    reads.invalidate();
    expect(reads.shownTasks.get('job-a')).toBeDefined();
  });
});
