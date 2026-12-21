import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  getAgentJob,
  getAgentJobThread,
  type AgentJobApi,
  type AgentJobUsageApi,
  type AgentThreadApi,
} from './agents';
import { createAgentReadScope, PREFETCH_FRESH_MS } from './agentReadScope';

vi.mock('./agents', () => ({ getAgentJob: vi.fn(), getAgentJobThread: vi.fn() }));

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (cause: Error) => void;
  const promise = new Promise<T>((done, failed) => {
    resolve = done;
    reject = failed;
  });
  return { promise, resolve, reject };
}

const JOB = { id: 'job-a' } as AgentJobApi;

beforeEach(() => vi.resetAllMocks());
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

  it('answers the opening that follows from the read made ahead, settled or not', async () => {
    vi.mocked(getAgentJob).mockResolvedValue(JOB);
    vi.mocked(getAgentJobThread).mockResolvedValue(THREAD);
    const reads = createAgentReadScope();
    reads.prefetch('job-a');
    expect(getAgentJob).toHaveBeenCalledOnce();
    expect(getAgentJobThread).toHaveBeenCalledWith('job-a', { anchor: true });
    // The sidebar and the page both read it while the route loads.
    expect(await reads.getAgentJob('job-a')).toBe(JOB);
    expect(await reads.getAgentJobThread('job-a', { anchor: true })).toBe(THREAD);
    expect(await reads.getAgentJob('job-a')).toBe(JOB);
    expect(getAgentJob).toHaveBeenCalledOnce();
    expect(getAgentJobThread).toHaveBeenCalledOnce();
  });

  it('reads ahead once while that read is fresh, and asks again after', async () => {
    vi.useFakeTimers();
    vi.mocked(getAgentJob).mockResolvedValue(JOB);
    vi.mocked(getAgentJobThread).mockResolvedValue(THREAD);
    const reads = createAgentReadScope();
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
    const reads = createAgentReadScope();
    reads.prefetch('job-a');
    await reads.getAgentJobThread('job-a', { cursor: 'older' });
    await reads.getAgentJobThread('job-a', { after: 'tail' });
    await reads.getAgentJobThread('job-a');
    expect(getAgentJobThread).toHaveBeenCalledTimes(4);
  });

  it('drops the read made ahead when the owner or a reload invalidates', async () => {
    vi.mocked(getAgentJob).mockResolvedValue(JOB);
    vi.mocked(getAgentJobThread).mockResolvedValue(THREAD);
    const reads = createAgentReadScope();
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
    // An open while it is pending shares its failure, as any joined read does.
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
    runtime: { source: 'runtime', input_tokens: 1, output_tokens: 1, cache_read_tokens: null },
  } as AgentJobUsageApi;

  it('keeps one snapshot per job and answers nothing before one is kept', () => {
    const reads = createAgentReadScope();
    expect(reads.getUsage('job-a')).toBeUndefined();
    // A deployment without a ledger is an answer too, not a gap to re-read.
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
