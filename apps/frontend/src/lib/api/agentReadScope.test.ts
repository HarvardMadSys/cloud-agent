import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { deferred } from '@/test/deferred';
import { attemptLog, text } from '@/test/trajectories';
import {
  getAgentJob,
  getAgentJobThread,
  readTrajectoryPage,
  type AgentJobApi,
  type AgentThreadApi,
} from './agents';
import { createAgentReadScope, PREFETCH_FRESH_MS } from './agentReadScope';

vi.mock('./agents', () => ({
  getAgentJob: vi.fn(),
  getAgentJobThread: vi.fn(),
  readTrajectoryPage: vi.fn(),
}));

const JOB = { id: 'job-a' } as AgentJobApi;
const LIVE = { live: () => true };

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(readTrajectoryPage).mockResolvedValue({ attempts: [], next: null });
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
    const joined = reads.getAgentJobThread('job-a', { anchor: true });
    const older = reads.getAgentJobThread('job-a', { cursor: 'older' });
    const other = reads.getAgentJobThread('job-b', { anchor: true });
    expect(getAgentJobThread).toHaveBeenCalledTimes(3);
    reads.invalidate('job-a');
    reads.getAgentJobThread('job-a', { anchor: true });
    reads.getAgentJobThread('job-a', { cursor: 'older' });
    const otherJoined = reads.getAgentJobThread('job-b', { anchor: true });
    expect(getAgentJobThread).toHaveBeenCalledTimes(5);
    held.resolve(null);
    await Promise.all([anchor, joined, older, other, otherJoined]);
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

  it('never answers a read whose session ended, and asks again in the next one', async () => {
    const held = deferred<AgentJobApi>();
    vi.mocked(getAgentJob).mockReturnValueOnce(held.promise).mockResolvedValue(JOB);
    const reads = createAgentReadScope();
    const ended = vi.fn();
    void reads.getAgentJob('job-a').then(ended, ended);
    appQueryClient.clear();
    held.resolve(JOB);
    await new Promise((done) => setTimeout(done, 0));
    expect(ended).not.toHaveBeenCalled();
    expect(await reads.getAgentJob('job-a')).toBe(JOB);
    expect(getAgentJob).toHaveBeenCalledTimes(2);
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
    const joined = reads.getAgentJob('job-a');
    expect(getAgentJob).toHaveBeenCalledTimes(2);
    fresh.resolve(JOB);
    await Promise.all([second, joined]);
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

describe('the page of steps read ahead', () => {
  const page = { attempts: [attemptLog()], next: null };
  const FROM_START = { after: 0 };
  const settle = () => new Promise((resolve) => setTimeout(resolve));

  beforeEach(() => {
    vi.mocked(getAgentJob).mockResolvedValue(JOB);
    vi.mocked(getAgentJobThread).mockResolvedValue(null);
    vi.mocked(readTrajectoryPage).mockResolvedValue(page);
  });

  /** How often the server was asked for a page of steps. */
  const asked = () => vi.mocked(readTrajectoryPage).mock.calls.length;

  it('for a mouse that rests is asked for once the row has answered, and serves one open', async () => {
    const row = deferred<AgentJobApi>();
    vi.mocked(getAgentJob).mockReturnValue(row.promise);
    const reads = createAgentReadScope(LIVE);
    reads.prefetch('job-a');
    await settle();
    expect(readTrajectoryPage).not.toHaveBeenCalled();
    row.resolve(JOB);
    await settle();
    expect(readTrajectoryPage).toHaveBeenCalledExactlyOnceWith('job-a', FROM_START);
    expect(await reads.readTrajectoryPage('job-a')).toBe(page);
    expect(asked()).toBe(1);
    await settle();
    await reads.readTrajectoryPage('job-a');
    expect(asked()).toBe(2);
  });

  it('for a click is asked for at once, and is the one that the page then waits for', async () => {
    vi.mocked(getAgentJob).mockReturnValue(new Promise(() => undefined));
    const reads = createAgentReadScope();
    reads.prefetch('job-a', { opening: true });
    expect(asked()).toBe(1);
    const { signal } = new AbortController();
    expect(await reads.readTrajectoryPage('job-a', { signal })).toBe(page);
    expect(asked()).toBe(1);
  });

  it('is asked for once by a mouse that rests and then clicks', async () => {
    const reads = createAgentReadScope(LIVE);
    reads.prefetch('job-a');
    await settle();
    reads.prefetch('job-a', { opening: true });
    await reads.readTrajectoryPage('job-a');
    expect(asked()).toBe(1);
  });

  it('is asked for once by a click before the row has answered', async () => {
    const row = deferred<AgentJobApi>();
    vi.mocked(getAgentJob).mockReturnValue(row.promise);
    const reads = createAgentReadScope(LIVE);
    reads.prefetch('job-a');
    reads.prefetch('job-a', { opening: true });
    await reads.readTrajectoryPage('job-a');
    row.resolve(JOB);
    await settle();
    expect(asked()).toBe(1);
  });

  it('serves no read from another place, which has its own signal', async () => {
    const reads = createAgentReadScope(LIVE);
    reads.prefetch('job-a', { opening: true });
    const { signal } = new AbortController();
    await reads.readTrajectoryPage('job-a', { after: 5, signal });
    expect(vi.mocked(readTrajectoryPage).mock.calls).toEqual([
      ['job-a', FROM_START],
      ['job-a', { after: 5, signal }],
    ]);
  });

  it('is not asked for once the mouse has left, unless the task is opened', async () => {
    const reads = createAgentReadScope(LIVE);
    const left = new AbortController();
    reads.prefetch('job-a', { signal: left.signal });
    left.abort();
    await settle();
    expect(asked()).toBe(0);

    const opened = new AbortController();
    reads.prefetch('job-b', { signal: opened.signal });
    opened.abort();
    reads.prefetch('job-b', { opening: true });
    await settle();
    expect(readTrajectoryPage).toHaveBeenCalledExactlyOnceWith('job-b', FROM_START);
  });

  it('is not asked for by a read ahead that does not want it', async () => {
    const reads = createAgentReadScope(LIVE);
    reads.prefetch('job-a', { steps: false });
    await settle();
    expect(asked()).toBe(0);
    reads.prefetch('job-a');
    await settle();
    expect(getAgentJob).toHaveBeenCalledOnce();
    expect(asked()).toBe(1);
  });

  it('is asked for only of the conversation that was wanted last', async () => {
    const reads = createAgentReadScope(LIVE);
    reads.prefetch('job-a');
    reads.prefetch('job-b');
    await settle();
    expect(readTrajectoryPage).toHaveBeenCalledExactlyOnceWith('job-b', FROM_START);
  });

  it('is not asked for before a click while no pushes would say that it is out of date', async () => {
    const reads = createAgentReadScope();
    reads.prefetch('job-a');
    await settle();
    expect(asked()).toBe(0);
  });

  it('is read again after a change, a failure, and once it is old', async () => {
    const reads = createAgentReadScope(LIVE);
    reads.prefetch('job-a');
    await settle();
    reads.invalidate('job-b');
    reads.invalidate('job-a');
    await reads.readTrajectoryPage('job-a');
    expect(asked()).toBe(2);

    vi.mocked(readTrajectoryPage).mockRejectedValueOnce(new Error('offline'));
    reads.prefetch('job-a');
    await settle();
    expect(await reads.readTrajectoryPage('job-a')).toBe(page);
    expect(asked()).toBe(4);

    vi.useFakeTimers();
    reads.invalidate();
    reads.prefetch('job-a');
    await vi.advanceTimersByTimeAsync(PREFETCH_FRESH_MS);
    expect(asked()).toBe(5);
    await reads.readTrajectoryPage('job-a');
    expect(asked()).toBe(6);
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
      trajectory: new Map([
        [
          'job-a',
          [41, 42].map((attemptId) => attemptLog([text('Said')], { attempt_id: attemptId })),
        ],
      ]),
      ended: true,
      prompts: new Map(),
    });
    return reads;
  }
  const settle = () => new Promise((resolve) => setTimeout(resolve));

  it('is read ahead at a turn that started since as its page reads it', async () => {
    const reads = shownBefore();
    reads.shownTasks.addTurn('thread-a', 'job-a2');
    reads.prefetch('job-a2');
    await settle();
    expect(getAgentJobThread).toHaveBeenCalledExactlyOnceWith('job-a2', { anchor: true });
    expect(readTrajectoryPage).toHaveBeenCalledExactlyOnceWith('job-a2', { after: 41 });
  });

  it('is read ahead from where it was left', async () => {
    const reads = shownBefore();
    reads.prefetch('job-a');
    await settle();
    expect(getAgentJobThread).toHaveBeenCalledExactlyOnceWith('job-a', { after: 'then' });
    // The newest attempt that is held is read again.
    expect(readTrajectoryPage).toHaveBeenCalledExactlyOnceWith('job-a', { after: 41 });
    await reads.readTrajectoryPage('job-a', { after: 41 });
    expect(readTrajectoryPage).toHaveBeenCalledOnce();
    // What changed makes reads stale; the copy is read again behind the page anyway.
    reads.invalidate();
    expect(reads.shownTasks.get('job-a')).toBeDefined();
  });
});
