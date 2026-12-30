// @vitest-environment jsdom
import {
  answerOnce,
  answerWith,
  asked,
  endedTurn,
  hold,
  lastStream,
  logOf,
  refusal,
  resetServer,
  runningTurn,
  serve,
  server,
  settle,
  tell,
  textFrame,
  textsOf,
} from '@/test/turnReads';
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentJobGitMetadata } from '@/lib/api/agents';
import { drawReconnectsAt } from '@/lib/api/reconnectTestSupport';
import { APIError } from '@/lib/utils/errors';
import {
  PUSH_BATCH_MS,
  receiveJobChange,
  resetAgentPush,
  setAgentPushLive,
} from '@/components/features/agents/agentPush';
import {
  STREAM_RETRY_MAX_MS,
  STREAM_RETRY_MIN_MS,
} from '@/components/features/agents/useTurnStream';
import { useAgentJob } from './useAgentJob';

// A running turn whose stream the server refuses, or cannot be reached for. Each wait is drawn at
// random (`reconnectDelay`), so every test says where in its range the draw falls.

const running = runningTurn(1, { current_attempt_id: 10 });
const ended = endedTurn(1, { current_attempt_id: 10, revision: 5 });
const ENDED = [logOf(ended, ['One', 'Last words'])];

const unreachable = () => Promise.reject(new APIError('NETWORK_ERROR', 'Failed to fetch'));
const refused = (status: number, retryAfter?: number) => refusal(status, { retryAfter });

async function open() {
  const page = renderHook(({ id }) => useAgentJob(id), { initialProps: { id: running.id } });
  await settle();
  return page;
}

/** How often each part of the conversation was read: its row, turns, steps and workspace status. */
const conversationReads = () => [
  ...(['row', 'thread', 'steps'] as const).map((part) => asked(part).length),
  vi.mocked(getAgentJobGitMetadata).mock.calls.length,
];

/** The owner's change stream says that the turn is over. */
async function pushEnd(): Promise<void> {
  await act(async () => {
    receiveJobChange({
      id: ended.id,
      thread_id: ended.thread_id,
      revision: ended.revision,
      state: ended.state,
      conversation_state: ended.conversation_state,
    });
  });
  await settle(PUSH_BATCH_MS);
}

beforeEach(() => {
  resetServer();
  resetAgentPush();
  vi.mocked(getAgentJobGitMetadata).mockClear();
  vi.useFakeTimers();
  serve([running], [logOf(running, ['One'])]);
});
afterEach(() => {
  cleanup();
  resetAgentPush();
  vi.useRealTimers();
});

describe('a stream that cannot connect', () => {
  beforeEach(() => drawReconnectsAt(1));

  it('has the conversation read, which ends a turn that has ended with its last steps', async () => {
    answerWith('stream', unreachable);
    answerOnce('row');
    const row = hold('row');
    const { result } = await open();
    expect(result.current.job?.state).toBe('running');
    serve([ended], ENDED);
    await row.release();
    expect(result.current.job?.state).toBe('needs_review');
    expect(textsOf(result.current.trajectory)).toEqual(['One', 'Last words']);
    await settle(STREAM_RETRY_MAX_MS);
    expect(asked('stream')).toHaveLength(1);
  });

  it('is opened again after a pause that grows while the turn runs', async () => {
    answerOnce('stream', unreachable);
    answerOnce('stream', unreachable);
    const { result } = await open();
    expect(asked('stream')).toHaveLength(1);
    expect(conversationReads()).toEqual([2, 2, 2, 2]);
    expect(result.current.job?.state).toBe('running');

    await settle(STREAM_RETRY_MIN_MS);
    expect(asked('stream')).toHaveLength(2);
    await settle(STREAM_RETRY_MIN_MS);
    expect(asked('stream')).toHaveLength(2);
    await settle(STREAM_RETRY_MIN_MS);
    expect(asked('stream')).toHaveLength(3);
    await settle(STREAM_RETRY_MAX_MS);
    expect(asked('stream')).toHaveLength(3);
  });

  it('has the conversation read once more when it opens, in place of a read that failed', async () => {
    answerOnce('stream', unreachable);
    answerOnce('steps');
    answerOnce('steps', refused(500));
    answerOnce('steps', refused(500));
    const { result } = await open();
    expect(result.current.error).toBe('Refused with 500');
    const steps = asked('steps').length;

    await settle(STREAM_RETRY_MIN_MS);
    expect(asked('stream')).toHaveLength(2);
    expect(asked('steps')).toHaveLength(steps + 1);
    expect(result.current.error).toBeNull();
    expect(result.current.job?.state).toBe('running');

    // The next connection follows one that was open.
    lastStream().drop();
    await settle(STREAM_RETRY_MIN_MS);
    expect(asked('stream')).toHaveLength(3);
    expect(asked('steps')).toHaveLength(steps + 1);
  });

  it('has the conversation read when the end of its turn is pushed before it is open again', async () => {
    answerOnce('stream', unreachable);
    const { result } = await open();
    serve([ended], ENDED);
    await pushEnd();
    expect(result.current.job?.state).toBe('needs_review');
    expect(textsOf(result.current.trajectory)).toEqual(['One', 'Last words']);
    expect(asked('steps')).toHaveLength(3);
    await settle(STREAM_RETRY_MAX_MS);
    expect(asked('stream')).toHaveLength(1);
  });
});

describe('a stream that the server refuses', () => {
  // The least that a draw gives: half of the ceiling, after what the server asks for.
  beforeEach(() => drawReconnectsAt(0));

  it('with a 429 is waited for, no less than it asks, and only the row is read', async () => {
    answerOnce('stream', refused(429, 5));
    answerOnce('stream', refused(429, 5));
    await open();
    await settle(5_000 + STREAM_RETRY_MIN_MS / 2 - 1);
    expect(asked('stream')).toHaveLength(1);
    await settle(1);
    expect(asked('stream')).toHaveLength(2);
    // Refused again: the same floor, then half of a ceiling twice as high.
    await settle(5_000 + STREAM_RETRY_MIN_MS - 1);
    expect(asked('stream')).toHaveLength(2);
    await settle(1);
    expect(asked('stream')).toHaveLength(3);
    expect(conversationReads()).toEqual([3, 1, 1, 1]);
  });

  it('with a 502, as during a restart, has the conversation read', async () => {
    answerOnce('stream', refused(502));
    await open();
    expect(conversationReads()).toEqual([2, 2, 2, 2]);
    await settle(STREAM_RETRY_MIN_MS / 2 - 1);
    expect(asked('stream')).toHaveLength(1);
    await settle(1);
    expect(asked('stream')).toHaveLength(2);
  });

  it('with a 503 has the conversation read, and is waited for as it asks', async () => {
    answerOnce('stream', refused(503, 5));
    await open();
    expect(conversationReads()).toEqual([2, 2, 2, 2]);
    await settle(5_000 + STREAM_RETRY_MIN_MS / 2 - 1);
    expect(asked('stream')).toHaveLength(1);
    await settle(1);
    expect(asked('stream')).toHaveLength(2);
  });

  it('has the conversation read when it opens after a failure, a 429 between', async () => {
    answerOnce('stream', refused(502));
    answerOnce('stream', refused(429, 5));
    answerOnce('steps');
    answerOnce('steps', refused(500));
    answerOnce('steps', refused(500));
    const { result } = await open();
    expect(result.current.error).toBe('Refused with 500');
    await settle(STREAM_RETRY_MIN_MS / 2);
    expect(asked('stream')).toHaveLength(2);
    const steps = asked('steps').length;
    await settle(5_000 + STREAM_RETRY_MIN_MS);
    expect(asked('stream')).toHaveLength(3);
    expect(asked('steps')).toHaveLength(steps + 1);
    expect(result.current.error).toBeNull();
  });

  it('with every request ends its turn all the same, with the last steps', async () => {
    answerWith('stream', refused(429, 5));
    const { result } = await open();
    expect(result.current.job?.state).toBe('running');
    serve([ended], ENDED);
    await settle(5_000 + STREAM_RETRY_MIN_MS / 2);
    expect(asked('stream')).toHaveLength(2);
    expect(result.current.job?.state).toBe('needs_review');
    expect(textsOf(result.current.trajectory)).toEqual(['One', 'Last words']);
    expect(asked('steps')).toHaveLength(2);
    await settle(5_000 + STREAM_RETRY_MAX_MS);
    expect(asked('stream')).toHaveLength(2);
  });

  it('ends a turn whose pushed end was left to the request that is then refused', async () => {
    act(() => setAgentPushLive(true));
    const stream = hold('stream');
    answerWith('stream', refused(429, 5));
    const { result } = await open();
    serve([ended], ENDED);
    await pushEnd();
    expect(asked('row')).toHaveLength(2);
    expect(result.current.job?.state).toBe('running');
    await stream.release(refused(429, 5));
    expect(result.current.job?.state).toBe('needs_review');
    expect(textsOf(result.current.trajectory)).toEqual(['One', 'Last words']);
    await settle(5_000 + STREAM_RETRY_MAX_MS);
    expect(asked('stream')).toHaveLength(1);
  });

  it('is opened again after the last record it brought, and not after the last read', async () => {
    const { result } = await open();
    await tell(textFrame(10, 2, 'Two'), textFrame(10, 3, 'Three'));
    answerOnce('stream', refused(429, 5));
    lastStream().drop();
    await settle(5_000 + STREAM_RETRY_MIN_MS);
    expect(asked('stream')).toEqual(['job-1 after=10.1', 'job-1 after=10.3', 'job-1 after=10.3']);
    expect(textsOf(result.current.trajectory)).toEqual(['One', 'Two', 'Three']);
  });

  it('starts nothing on the page that its turn was left for', async () => {
    const other = endedTurn(1, { id: 'other', thread_id: 'elsewhere', current_attempt_id: 12 });
    serve([running, other], [logOf(running, ['One']), logOf(other, ['Elsewhere'])]);
    answerWith('stream', refused(429, 5));
    answerOnce('row');
    const row = hold('row');
    const { result, rerender } = await open();
    rerender({ id: 'other' });
    await settle();
    const before = server.requests.length;
    await row.release();
    await settle(60_000);
    expect(result.current.job?.id).toBe('other');
    expect(server.requests).toHaveLength(before);
  });
});
