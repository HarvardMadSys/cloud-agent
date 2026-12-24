import { beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentJobUsage, type AgentJobUsageApi } from '@/lib/api/agents';
import { deferred } from '@/test/deferred';
import { jobUsage } from '@/test/responses';

import { createJobUsageReads } from './jobUsageReads';

vi.mock('@/lib/api/agents', () => ({ getAgentJobUsage: vi.fn() }));

function usage(input: number, version?: string): AgentJobUsageApi {
  return jobUsage({ input_tokens: input, output_tokens: 1 }, { version: version ?? null });
}

const inputOf = (kept: AgentJobUsageApi | null | undefined) => kept?.runtime?.input_tokens;

beforeEach(() => {
  vi.mocked(getAgentJobUsage).mockReset();
});

describe('a turn’s usage, kept for one owner’s shell', () => {
  it('keeps one answer per job and answers nothing before one is kept', () => {
    const reads = createJobUsageReads();
    expect(reads.kept('job-a')).toBeUndefined();
    reads.keep('job-a', null);
    expect(reads.kept('job-a')).toBeNull();
    reads.keep('job-a', usage(1));
    expect(inputOf(reads.kept('job-a'))).toBe(1);
    expect(reads.kept('job-b')).toBeUndefined();
    reads.end();
  });

  it('never shares an answer across owners’ shells', () => {
    const alice = createJobUsageReads();
    const bob = createJobUsageReads();
    alice.keep('job-a', usage(1));
    expect(bob.kept('job-a')).toBeUndefined();
    bob.keep('job-a', null);
    expect(inputOf(alice.kept('job-a'))).toBe(1);
    alice.end();
    bob.end();
  });

  it('keeps the newer of two versioned answers, whichever came last', () => {
    const reads = createJobUsageReads();
    reads.keep('job-a', usage(5, '0005'));
    expect(inputOf(reads.keep('job-a', usage(4, '0004')))).toBe(5);
    expect(inputOf(reads.keep('job-a', usage(6, '0006')))).toBe(6);
    reads.end();
  });

  it('sends one request for two readers that come together, and shows both the answer', async () => {
    const held = deferred<AgentJobUsageApi>();
    vi.mocked(getAgentJobUsage).mockReturnValue(held.promise);
    const reads = createJobUsageReads();
    const seen: Array<number | null | undefined> = [];
    const unwatch = reads.watch('job-a', (kept) => seen.push(inputOf(kept)));

    const conversation = reads.read('job-a', new AbortController().signal);
    const panel = reads.read('job-a', new AbortController().signal);
    held.resolve(usage(7));

    expect(inputOf(await conversation)).toBe(7);
    expect(inputOf(await panel)).toBe(7);
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);
    expect(seen).toEqual([7]);
    unwatch();
    reads.end();
  });

  it('cancels the request only once every reader has left', async () => {
    vi.mocked(getAgentJobUsage).mockImplementation(() => new Promise(() => {}));
    const reads = createJobUsageReads();
    const first = new AbortController();
    const second = new AbortController();
    void reads.read('job-a', first.signal).catch(() => undefined);
    void reads.read('job-a', second.signal).catch(() => undefined);
    const request = vi.mocked(getAgentJobUsage).mock.calls[0][1]!;

    first.abort();
    expect(request.aborted).toBe(false);
    second.abort();
    expect(request.aborted).toBe(true);
    reads.end();
  });

  it('keeps a usage pushed without a version over a read that left before it', async () => {
    const held = deferred<AgentJobUsageApi>();
    vi.mocked(getAgentJobUsage).mockReturnValue(held.promise);
    const reads = createJobUsageReads();

    const read = reads.read('job-a', new AbortController().signal);
    reads.keep('job-a', usage(9));
    held.resolve(usage(3));

    expect(inputOf(await read)).toBe(9);
    expect(inputOf(reads.kept('job-a'))).toBe(9);
    reads.end();
  });

  it('keeps nothing once the shell has ended', () => {
    const reads = createJobUsageReads();
    reads.keep('job-a', usage(1));
    reads.end();
    expect(reads.kept('job-a')).toBeUndefined();
  });
});
