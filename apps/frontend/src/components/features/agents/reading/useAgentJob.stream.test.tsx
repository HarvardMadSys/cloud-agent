// @vitest-environment jsdom
import {
  answerOnce,
  asked,
  attemptFrame,
  endedTurn,
  forgetAsked,
  hold,
  lastStream,
  logOf,
  refusal,
  resetServer,
  rowFrame,
  runningTurn,
  serve,
  server,
  settle,
  tell,
  textFrame,
  textsOf,
  waitingTurn,
} from '@/test/turnReads';
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import { recordFrame, turnFrame } from '@/lib/api/responseTestSupport';
import { attemptLog, call, text, thinking } from '@/test/trajectories';
import {
  PUSH_BATCH_MS,
  receiveJobChange,
  resetAgentPush,
} from '@/components/features/agents/agentPush';
import { STREAM_BATCH_MS } from '@/components/features/agents/useTrajectoryLog';
import { STREAM_RETRY_MAX_MS } from '@/components/features/agents/useTurnStream';
import { useAgentJob } from './useAgentJob';

// A running turn that a page follows over its stream.

const running = runningTurn(1, { current_attempt_id: 10 });
const ended: AgentJobApi = {
  ...running,
  state: 'succeeded',
  conversation_state: 'idle',
  revision: 5,
};
const RUNNING = logOf(running, ['One']);

/** How many times the page was drawn. */
let draws: number;

async function open(jobId = running.id) {
  const page = renderHook(
    ({ id }) => {
      draws += 1;
      return useAgentJob(id);
    },
    { initialProps: { id: jobId } },
  );
  await settle();
  draws = 0;
  return page;
}

/** What the owner's change stream says of the turn. */
async function push(row: AgentJobApi): Promise<void> {
  const { id, thread_id: threadId, revision, state, conversation_state: conversation } = row;
  await act(async () => {
    receiveJobChange({
      id,
      thread_id: threadId,
      revision,
      state,
      conversation_state: conversation,
    });
  });
  await settle(PUSH_BATCH_MS);
}

beforeEach(() => {
  resetServer();
  resetAgentPush();
  vi.useFakeTimers();
  serve([running], [RUNNING]);
});
afterEach(() => {
  cleanup();
  resetAgentPush();
  vi.useRealTimers();
});

describe('the stream of a turn', () => {
  it('opens once all that was done is read, at the place that the log has reached', async () => {
    const steps = hold('steps');
    const { result } = await open();
    await push({ ...running, revision: 2 });
    expect(result.current.job?.state).toBe('running');
    expect(server.streams).toHaveLength(0);
    server.attempts = [logOf(running, ['One', 'Two'])];
    await steps.release();
    expect(asked('stream')).toEqual(['job-1 after=10.2']);
    await settle(20_000);
    expect(server.streams).toHaveLength(1);
    expect(asked('steps')).toHaveLength(1);
  });

  it('is not opened for a turn that is over', async () => {
    serve([ended], [logOf(ended, ['One'])]);
    await open();
    await settle(60_000);
    expect(server.streams).toHaveLength(0);
  });

  it('is drawn 100 ms after its first record, with all that came meanwhile', async () => {
    const { result } = await open();
    await tell(textFrame(10, 2, 'Two'));
    await settle(STREAM_BATCH_MS / 2);
    await tell(textFrame(10, 3, 'Three'), textFrame(10, 4, 'Four'));
    expect(draws).toBe(0);
    await settle(STREAM_BATCH_MS / 2);
    expect(textsOf(result.current.trajectory)).toEqual(['One', 'Two', 'Three', 'Four']);
    expect(result.current.job?.events).toHaveLength(4);
    expect(draws).toBe(1);
  });

  it('tells how the turn stands at once, with the records that came before', async () => {
    const { result } = await open();
    await tell(
      textFrame(10, 2, 'Sign in'),
      turnFrame('running', { current_attempt_id: 10, waiting_for_sign_in: true }),
    );
    expect(result.current.threadJobs[0].waiting_for_sign_in).toBe(true);
    expect(textsOf(result.current.trajectory)).toEqual(['One', 'Sign in']);
    await tell(turnFrame('running', { current_attempt_id: 10 }));
    expect(result.current.threadJobs[0].waiting_for_sign_in).toBe(false);
  });

  it('changes nothing with records that the page has', async () => {
    const { result } = await open();
    await tell(textFrame(10, 2, 'Two'));
    await settle(STREAM_BATCH_MS);
    const { trajectory } = result.current;
    await tell(textFrame(10, 1, 'One'), textFrame(10, 2, 'Two'));
    await settle(STREAM_BATCH_MS);
    expect(result.current.trajectory).toBe(trajectory);
  });

  it('goes on to the attempt that replaces the one it had', async () => {
    const { result } = await open();
    const next = { ...running, current_attempt_id: 11 };
    await tell(
      attemptFrame({ ...RUNNING, status: 'superseded' }),
      attemptFrame(logOf(next, [])),
      textFrame(11, 1, 'Again'),
      rowFrame(next),
    );
    expect(result.current.job?.currentAttemptId).toBe(11);
    expect(result.current.threadJobs[0].current_attempt_id).toBe(11);
    expect(result.current.trajectory.get('job-1')?.map(({ status }) => status)).toEqual([
      'superseded',
      'running',
    ]);
    expect(textsOf(result.current.trajectory)).toEqual(['One', 'Again']);
    expect(asked('steps')).toHaveLength(1);
  });

  it('changes nothing with an attempt that stands as the page has it', async () => {
    const { result } = await open();
    const { trajectory } = result.current;
    await tell(attemptFrame(RUNNING));
    expect(result.current.trajectory).toBe(trajectory);
  });

  it('leaves out nothing of an attempt when it fails right after telling of the next one', async () => {
    const { result } = await open();
    const next = { ...running, current_attempt_id: 11 };
    const before = { ...RUNNING, status: 'superseded' } as const;
    // It tells how both stand before it brings the last records of the first.
    await tell(attemptFrame(before), attemptFrame(logOf(next, [])));
    serve(
      [next],
      [{ ...logOf(running, ['One', 'Last words']), status: 'superseded' }, logOf(next, ['Again'])],
    );
    answerOnce('stream', refusal(502));
    lastStream().drop();
    await settle(STREAM_RETRY_MAX_MS);
    expect(textsOf(result.current.trajectory)).toEqual(['One', 'Last words', 'Again']);
  });

  it('goes on from the last record it brought when its connection drops', async () => {
    const { result } = await open();
    await tell(textFrame(10, 2, 'Two'));
    lastStream().drop();
    await settle(1_000);
    expect(asked('stream')).toEqual(['job-1 after=10.1', 'job-1 after=10.2']);
    await tell(textFrame(10, 3, 'Three'));
    await settle(STREAM_BATCH_MS);
    expect(textsOf(result.current.trajectory)).toEqual(['One', 'Two', 'Three']);
    expect(asked('steps')).toHaveLength(1);
  });

  it.each([
    [
      'a call that ends',
      call('Bash', { command: 'ls' }, null, { state: 'open' }),
      [{ record: 'end', output: 'README.md' }],
      call('Bash', { command: 'ls' }, 'README.md'),
    ],
    [
      'a thought that goes on',
      thinking('First half, ', { state: 'open' }),
      [{ record: 'grow', text: 'second half.' }],
      thinking('First half, second half.', { state: 'open' }),
    ],
    [
      'an answer that ends',
      text('First half, ', { state: 'open' }),
      [{ record: 'grow', text: 'second half.' }, { record: 'end' }],
      text('First half, second half.'),
    ],
  ])(
    'shows a step once when its turn is opened halfway through it: %s',
    async (_, before, records, after) => {
      const fields = { attempt_id: 10, job_id: running.id, status: 'running' } as const;
      server.attempts = [attemptLog([before], fields)];
      const halfway = await open();
      const news = records.map((record) => ({ attempt_id: 10, text: undefined, ...record }));
      await tell(...news.map((record, at) => recordFrame(at + 2, record)));
      await settle(STREAM_BATCH_MS);
      const { events } = halfway.result.current.job!;
      expect(events).toHaveLength(1);
      server.attempts = [attemptLog([after], { ...fields, seq: 1 + records.length })];
      const whole = await open();
      expect(events).toEqual(whole.result.current.job!.events);
    },
  );
});

describe('the end of a turn', () => {
  const OVER = [logOf(ended, ['One', 'Last words'])];

  it('is told by its stream, and the conversation is then read once', async () => {
    const { result } = await open();
    forgetAsked();
    serve([ended], OVER);
    await tell(textFrame(10, 2, 'Last words'), rowFrame(ended));
    expect([...server.requests].sort()).toEqual([
      'row job-1',
      'steps job-1',
      'thread job-1 after=1',
    ]);
    expect(result.current.job?.state).toBe('needs_review');
    expect(textsOf(result.current.trajectory)).toEqual(['One', 'Last words']);
    expect(result.current.trajectory.get('job-1')?.[0].status).toBe('finished');
    await settle(60_000);
    expect(server.requests).toHaveLength(3);
    expect(server.streams).toHaveLength(1);
    expect(lastStream().isOpen()).toBe(false);
  });

  it('is left to its stream by a row that tells of it, so that its last records come first', async () => {
    const { result } = await open();
    server.jobs = [ended];
    await push(ended);
    expect(asked('row')).toHaveLength(2);
    expect(result.current.job?.state).toBe('running');
    expect(lastStream().isOpen()).toBe(true);
    server.attempts = OVER;
    await tell(textFrame(10, 2, 'Last words'), rowFrame(ended));
    expect(result.current.job?.state).toBe('needs_review');
    expect(textsOf(result.current.trajectory)).toEqual(['One', 'Last words']);
    expect(asked('steps')).toHaveLength(2);
  });

  it('is not undone by a row that was read while it ran', async () => {
    const { result } = await open();
    const stale = hold('row');
    await push({ ...running, revision: 3 });
    serve([ended], OVER);
    await tell(textFrame(10, 2, 'Last words'), rowFrame(ended));
    expect(result.current.job?.state).toBe('needs_review');
    await stale.release(() => running);
    expect(result.current.job?.state).toBe('needs_review');
    expect(result.current.threadJobs[0].state).toBe('succeeded');
    expect(server.streams).toHaveLength(1);
  });

  it('is not undone by a read of the conversation that began while it ran', async () => {
    const { result } = await open();
    const stale = hold('row');
    act(() => result.current.reload());
    serve([ended], OVER);
    await tell(textFrame(10, 2, 'Last words'), rowFrame(ended));
    await stale.release(() => running);
    expect(result.current.job?.state).toBe('needs_review');
    expect(server.streams).toHaveLength(1);
  });
});

describe('a read of the conversation while its stream is open', () => {
  it('keeps how the stream says that the turn stands over a row read before that', async () => {
    const { result } = await open();
    const row = hold('row');
    act(() => result.current.reload());
    await tell(turnFrame('running', { current_attempt_id: 10, waiting_for_sign_in: true }));
    await row.release();
    expect(result.current.loading).toBe(false);
    expect(result.current.threadJobs[0].waiting_for_sign_in).toBe(true);
    expect(server.streams).toHaveLength(1);
  });

  it('keeps the later attempt of a row that was read after that', async () => {
    const { result } = await open();
    const row = hold('row');
    act(() => result.current.reload());
    await tell(rowFrame(running));
    const next = { ...running, current_attempt_id: 11 };
    serve([next], [{ ...RUNNING, status: 'superseded' }, logOf(next, ['Again'])]);
    await row.release();
    expect(result.current.job?.currentAttemptId).toBe(11);
    expect(textsOf(result.current.trajectory)).toEqual(['One', 'Again']);
  });

  it('ends the turn once its row was read after that', async () => {
    const { result } = await open();
    const row = hold('row');
    act(() => result.current.reload());
    await tell(rowFrame(running));
    const ended = endedTurn(1, { current_attempt_id: 10 });
    serve([ended], [logOf(ended, ['One', 'Last'])]);
    await row.release();
    expect(result.current.job?.state).toBe('needs_review');
    expect(textsOf(result.current.trajectory)).toEqual(['One', 'Last']);
  });
});

describe('a turn that waits for the one before it', () => {
  it('is followed from its start, and has the end of the other once it begins', async () => {
    const waiting = waitingTurn(2);
    serve([running, waiting], [RUNNING]);
    const { result } = await open('job-2');
    expect(asked('stream')).toEqual(['job-2 after=0.0']);
    expect(asked('steps')).toEqual(['job-2']);

    const next = runningTurn(2, { current_attempt_id: 11 });
    serve([ended, next], [logOf(ended, ['One', 'Last words']), logOf(next, [])]);
    await tell(attemptFrame(logOf(next, [])), rowFrame(next));
    expect(result.current.job?.state).toBe('running');
    expect(result.current.job?.currentAttemptId).toBe(11);
    expect(textsOf(result.current.trajectory)).toEqual(['One', 'Last words']);
    await tell(textFrame(11, 1, 'Two'));
    await settle(STREAM_BATCH_MS);
    expect(textsOf(result.current.trajectory)).toEqual(['One', 'Last words', 'Two']);
    expect(server.streams).toHaveLength(1);
    expect(asked('steps')).toHaveLength(2);
  });
});

describe('a page that goes to another turn', () => {
  it('draws nothing more of what the stream it left still sends', async () => {
    const other = endedTurn(1, { id: 'other', thread_id: 'elsewhere', current_attempt_id: 12 });
    serve([running, other], [RUNNING, logOf(other, ['Elsewhere'])]);
    const { result, rerender } = await open();
    const left = lastStream();
    await tell(textFrame(10, 2, 'Not drawn yet'));
    rerender({ id: 'other' });
    left.send(textFrame(10, 3, 'Too late'), attemptFrame({ ...RUNNING, attempt_id: 13 }));
    await settle(STREAM_BATCH_MS);
    left.send(rowFrame(ended));
    await settle(STREAM_BATCH_MS);
    expect(left.isOpen()).toBe(false);
    expect(textsOf(result.current.trajectory)).toEqual(['Elsewhere']);
    expect([...result.current.trajectory.keys()]).toEqual(['other']);
    expect(result.current.job?.currentAttemptId).toBe(12);
    expect(asked('row')).toEqual(['job-1', 'other']);
  });
});
