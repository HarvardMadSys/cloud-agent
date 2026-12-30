// @vitest-environment jsdom
import {
  answerOnce,
  asked,
  endedTurn,
  forgetAsked,
  hold,
  liveTurn,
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
  unanswered,
  waitingTurn,
} from '@/test/turnReads';
import { act, cleanup, renderHook } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentThreadMessageApi } from '@/lib/api/agents';
import { attemptsOf } from '@/lib/trajectory/trajectory';
import { attemptLog, text } from '@/test/trajectories';
import { AgentReadProvider } from '@/components/features/agents/AgentReadProvider';
import { STEPS_WAIT_MS, useAgentJob } from './useAgentJob';

// A conversation that a page holds, read again, and gone on with in its next turn.

const first = endedTurn(1);
const second = endedTurn(2);
const FIRST = logOf(first, ['One']);
const SECOND = logOf(second, ['Two']);

const message = (
  id: number,
  jobId: string,
  role: 'user' | 'assistant',
  content: string,
  fields: Partial<AgentThreadMessageApi> = {},
): AgentThreadMessageApi => ({ id, job_id: jobId, role, content, created_at: null, ...fields });

/** Every state that was drawn, one after another: the turn, how it stands, and all texts. */
let drawn: string[];

function open(jobId: string, options?: Omit<Parameters<typeof renderHook>[1], 'initialProps'>) {
  drawn = [];
  return renderHook(
    ({ id }: { id: string }) => {
      const page = useAgentJob(id);
      const { job, trajectory } = page;
      const now = job ? `${job.id} ${job.state}: ${textsOf(trajectory).join(', ')}` : 'nothing';
      if (now !== drawn.at(-1)) drawn.push(now);
      return page;
    },
    { ...(options as object), initialProps: { id: jobId } },
  );
}
type Opened = ReturnType<typeof open>;

/** Opens the turn, reads its conversation whole, and forgets how. */
async function opened(jobId: string): Promise<Opened> {
  const page = open(jobId);
  await settle();
  expect(page.result.current.loading).toBe(false);
  drawn = [];
  forgetAsked();
  return page;
}

function reload({ result }: Opened): void {
  act(() => result.current.reload());
}

beforeEach(() => {
  resetServer();
  vi.useFakeTimers();
  serve([first, second], [FIRST, SECOND]);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('a turn that is read again', () => {
  it('asks once for its row, for what the conversation gained, and for its newest attempt', async () => {
    const third = endedTurn(3);
    serve([first, second, third], [FIRST, SECOND, logOf(third, ['Three'])]);
    const page = await opened('job-3');
    const { trajectory, job } = page.result.current;
    reload(page);
    await settle();
    expect([...server.requests].sort()).toEqual([
      'row job-3',
      'steps job-3 after=2',
      'thread job-3 after=2',
    ]);
    // Nothing is new, so nothing is made again.
    expect(page.result.current.trajectory).toBe(trajectory);
    expect(page.result.current.job?.historyTurns?.[0]).toBe(job?.historyTurns?.[0]);
    expect(drawn).toEqual(['job-3 needs_review: One, Two, Three']);
  });

  it('stays as it is until all of it is read, and then changes in one step', async () => {
    server.pageSize = 1;
    serve([first, runningTurn(2)], [FIRST, logOf(runningTurn(2), ['Two'])]);
    const page = await opened('job-2');
    const third = attemptLog([text('Again')], { attempt_id: 3, job_id: 'job-2', turn_no: 2 });
    serve([first, { ...second, current_attempt_id: 3 }], [FIRST, SECOND, third]);
    const older = [hold('steps'), hold('steps')];
    reload(page);
    await older[0].release();
    await settle(STEPS_WAIT_MS * 2);
    expect(drawn).toEqual(['job-2 running: One, Two']);
    expect(page.result.current.loading).toBe(true);
    await older[1].release();
    expect(drawn).toEqual(['job-2 running: One, Two', 'job-2 needs_review: One, Two, Again']);
    expect(page.result.current.loading).toBe(false);
  });

  it('keeps what its stream brings meanwhile, over a read that has less', async () => {
    serve([first, runningTurn(2)], [FIRST, logOf(runningTurn(2), ['Two'])]);
    const page = await opened('job-2');
    const steps = hold('steps');
    reload(page);
    await tell(textFrame(2, 2, 'Three'));
    await settle(100);
    expect(textsOf(page.result.current.trajectory)).toEqual(['One', 'Two', 'Three']);
    await steps.release();
    expect(textsOf(page.result.current.trajectory)).toEqual(['One', 'Two', 'Three']);
    expect(page.result.current.job?.state).toBe('running');
    expect(server.streams).toHaveLength(1);
  });

  it('keeps what it has when the read fails, and adds what the next one brings', async () => {
    serve([first, runningTurn(2)], [FIRST, logOf(runningTurn(2), ['Two'])]);
    const page = await opened('job-2');
    answerOnce('steps', refusal(500));
    answerOnce('steps', refusal(500));
    reload(page);
    await settle();
    expect(page.result.current.error).toBe('Refused with 500');
    expect(page.result.current.loading).toBe(false);
    await tell(textFrame(2, 2, 'Three'));
    await settle(100);
    server.attempts = [FIRST, logOf(runningTurn(2), ['Two', 'Three', 'Four'])];
    reload(page);
    await settle();
    expect(page.result.current.error).toBeNull();
    expect(textsOf(page.result.current.trajectory)).toEqual(['One', 'Two', 'Three', 'Four']);
    expect(server.streams).toHaveLength(1);
  });

  it('is read on when it ended while it was read again', async () => {
    serve([first, runningTurn(2)], [FIRST, logOf(runningTurn(2), ['Two'])]);
    const page = await opened('job-2');
    const row = hold('row');
    reload(page);
    await settle();
    serve([first, second], [FIRST, logOf(second, ['Two', 'Last words'])]);
    await row.release();
    expect(drawn).toEqual(['job-2 running: One, Two', 'job-2 needs_review: One, Two, Last words']);
    expect(asked('steps')).toEqual(['job-2 after=1', 'job-2 after=1']);
  });
});

describe('the next turn of a conversation', () => {
  it('reads only what is new, and leaves the earlier turns as they were drawn', async () => {
    const page = await opened('job-2');
    const { trajectory } = page.result.current;
    const third = runningTurn(3);
    serve([first, second, third], [FIRST, SECOND, logOf(third, ['Three'])]);
    page.rerender({ id: 'job-3' });
    await settle();
    expect([...server.requests].sort()).toEqual([
      'row job-3',
      'steps job-3 after=1',
      'stream job-3 after=3.1',
      // What changed in the turns before those of the newest page, too.
      'thread job-3 after=1',
      'thread job-3 anchor=true',
    ]);
    expect(drawn).toEqual(['job-2 needs_review: One, Two', 'job-3 running: One, Two, Three']);
    for (const id of ['job-1', 'job-2'])
      expect(attemptsOf(page.result.current.trajectory, id)).toBe(attemptsOf(trajectory, id));
  });

  it('leaves the turn before it on the page until its row and its turns are read', async () => {
    serve([first, runningTurn(2)], [FIRST, logOf(runningTurn(2), ['Two'])]);
    const page = await opened('job-2');
    const left = server.streams[0];
    // It comes, and the turn is left before the page has drawn it.
    await tell(textFrame(2, 2, 'Last words'));
    serve([first, second, waitingTurn(3)], [FIRST, logOf(second, ['Two', 'Last words'])]);
    const row = hold('row');
    page.rerender({ id: 'job-3' });
    await settle(1_000);
    expect(left.isOpen()).toBe(false);
    expect(page.result.current.loading).toBe(true);
    expect(drawn.at(-1)).toBe('job-2 running: One, Two, Last words');
    await row.release();
    expect(drawn.at(-1)).toBe('job-3 queued: One, Two, Last words');
    expect(page.result.current.loading).toBe(false);
    expect(server.streams.map(({ jobId }) => jobId)).toEqual(['job-2', 'job-3']);
    expect(page.result.current.threadJobs.map(({ state }) => state)).toEqual([
      'succeeded',
      'succeeded',
      'queued',
    ]);
  });

  it('shows the turns before it whole while its own steps are read', async () => {
    const prompt = 'Write the parser, and handle the empty input too';
    const asked = { ...endedTurn(1), task_prompt: prompt };
    serve([asked], [FIRST]);
    const page = await opened('job-1');
    serve([asked, second], [FIRST, SECOND]);
    server.messages = [
      message(1, 'job-1', 'user', prompt.slice(0, 20), {
        content_truncated: true,
        next_offset: 20,
      }),
      message(2, 'job-1', 'assistant', 'One'),
      message(3, 'job-2', 'assistant', 'Stored'),
    ];
    const steps = hold('steps');
    page.rerender({ id: 'job-2' });
    await settle(STEPS_WAIT_MS);
    const earlier = () => page.result.current.job?.historyTurns?.[0];
    expect(page.result.current.loading).toBe(true);
    expect(page.result.current.job?.threadMessages?.at(-1)?.content).toBe('Stored');
    // The page had its prompt whole, and the conversation has only the beginning.
    expect(earlier()?.messages[0].content).toBe(prompt);
    expect(earlier()?.events).toMatchObject([{ kind: 'message', text: 'One' }]);
    const before = earlier();
    await steps.release();
    expect(earlier()).toBe(before);
    expect(page.result.current.job?.events).toMatchObject([{ kind: 'message', text: 'Two' }]);
  });

  it('shows the turn before it whole although only the stream has told of its end', async () => {
    serve([first, runningTurn(2)], [FIRST, logOf(runningTurn(2), ['Two'])]);
    const page = await opened('job-2');
    // The read that follows the end has not answered when the next turn is opened.
    answerOnce('row', unanswered);
    await tell(rowFrame(second));
    serve([first, second, waitingTurn(3)], [FIRST, SECOND]);
    server.messages = [message(1, 'job-2', 'assistant', 'Stored')];
    const steps = hold('steps');
    page.rerender({ id: 'job-3' });
    await settle(STEPS_WAIT_MS);
    expect(page.result.current.job?.id).toBe('job-3');
    expect(page.result.current.job?.historyTurns?.[1].events).toMatchObject([
      { kind: 'message', text: 'Two' },
    ]);
    await steps.release();
    expect(page.result.current.loading).toBe(false);
  });

  it('reads all that is new again when its first read was not finished', async () => {
    const page = await opened('job-2');
    const later = [endedTurn(3), endedTurn(4), endedTurn(5)];
    const logs = later.map((job) => logOf(job, [`Said in ${job.id}`]));
    serve([first, second, ...later], [FIRST, SECOND, ...logs]);
    server.pageSize = 1;
    const pages = [hold('steps'), hold('steps'), hold('steps')];
    page.rerender({ id: 'job-5' });
    await pages[0].release();
    await pages[1].release();
    expect(drawn.at(-1)).toBe('job-5 needs_review: One, Two, Said in job-4, Said in job-5');
    // The turn between is still to come when something asks for the conversation again.
    reload(page);
    await settle();
    expect(pages[2].isLeft()).toBe(true);
    expect(page.result.current.loading).toBe(false);
    expect(drawn.at(-1)).toBe(
      'job-5 needs_review: One, Two, Said in job-3, Said in job-4, Said in job-5',
    );
  });

  it('reads the turn it waited for again once it is claimed', async () => {
    serve([runningTurn(1), waitingTurn(2)], [logOf(runningTurn(1), ['One'])]);
    const page = await opened('job-2');
    serve(
      [first, runningTurn(2)],
      [logOf(first, ['One', 'Last words']), logOf(runningTurn(2), [])],
    );
    await tell(rowFrame(runningTurn(2)));
    expect(page.result.current.job?.state).toBe('running');
    expect(textsOf(page.result.current.trajectory)).toEqual(['One', 'Last words']);
    expect(asked('steps')).toEqual(['job-2']);
    expect(server.streams).toHaveLength(1);
  });

  it('gives way to the turn before it when the page goes back there first', async () => {
    const page = await opened('job-1');
    const later = hold('steps');
    page.rerender({ id: 'job-2' });
    await settle(STEPS_WAIT_MS);
    expect(page.result.current.job?.id).toBe('job-2');
    const steps = hold('steps');
    page.rerender({ id: 'job-1' });
    await settle(STEPS_WAIT_MS);
    expect(later.isLeft()).toBe(true);
    expect(page.result.current.job?.id).toBe('job-1');
    expect(page.result.current.job?.events).toMatchObject([{ kind: 'message', text: 'One' }]);
    await steps.release();
    expect(page.result.current.loading).toBe(false);
  });

  it('leaves the running turn before it to be read before it is followed again', async () => {
    const running = runningTurn(1);
    serve([running], [logOf(running, ['One'])]);
    const page = await opened('job-1');
    serve([running, waitingTurn(2)], [logOf(running, ['One', 'Missed'])]);
    hold('steps');
    page.rerender({ id: 'job-2' });
    await settle(STEPS_WAIT_MS);
    const steps = hold('steps');
    page.rerender({ id: 'job-1' });
    await settle(STEPS_WAIT_MS);
    expect(page.result.current.job?.state).toBe('running');
    expect(server.streams).toHaveLength(1);
    await steps.release();
    expect(server.streams.map(({ jobId, after }) => [jobId, after])).toEqual([
      ['job-1', '1.1'],
      ['job-1', '1.2'],
    ]);
  });
});

describe('another conversation', () => {
  const other = liveTurn({ id: 'other', thread_id: 'other-thread', current_attempt_id: 7 });

  it('starts from nothing', async () => {
    const page = await opened('job-2');
    server.jobs = [first, second, other];
    // Its first attempt began before the last one of the conversation that is left.
    const earlier = attemptLog([text('Else')], { attempt_id: 0.5, job_id: 'other' });
    server.attempts = [FIRST, SECOND, earlier, logOf(other, ['Elsewhere'])];
    page.rerender({ id: 'other' });
    await settle();
    expect(drawn).toEqual(['job-2 needs_review: One, Two', 'other running: Else, Elsewhere']);
    expect(asked('steps')).toEqual(['other after=1', 'other']);
    expect(server.streams.map(({ jobId, after }) => [jobId, after])).toEqual([['other', '7.1']]);
  });

  it('is read from its start when the page comes back from one it had only begun to read', async () => {
    const page = await opened('job-2');
    server.jobs = [first, second, other];
    server.attempts = [FIRST, SECOND, logOf(other, ['Elsewhere'])];
    server.pageSize = 1;
    page.rerender({ id: 'other' });
    await settle();
    page.rerender({ id: 'job-2' });
    await settle();
    expect(drawn.at(-1)).toBe('job-2 needs_review: One, Two');
    // Now it leaves while the older steps are still to come.
    server.attempts = [
      FIRST,
      SECOND,
      attemptLog([text('Else')], { attempt_id: 6, job_id: 'other', turn_no: 1 }),
      logOf(other, ['Elsewhere']),
    ];
    hold('steps');
    const newest = hold('steps');
    hold('steps');
    page.rerender({ id: 'other' });
    await newest.release();
    await settle(STEPS_WAIT_MS);
    expect(drawn.at(-1)).toBe('other running: Elsewhere');
    page.rerender({ id: 'job-2' });
    await settle();
    expect(drawn.at(-1)).toBe('job-2 needs_review: One, Two');
    expect(page.result.current.loading).toBe(false);
  });

  it('has nothing of a read that was left, however late that answers', async () => {
    server.jobs = [first, second, other];
    server.attempts = [FIRST, SECOND, logOf(other, ['Elsewhere'])];
    const row = hold('row');
    const steps = hold('steps');
    const page = open('job-2');
    await settle();
    page.rerender({ id: 'other' });
    await settle();
    expect(steps.isLeft()).toBe(true);
    await steps.release();
    await row.release();
    expect(drawn).toEqual(['nothing', 'other running: Elsewhere']);
    expect(server.requests.filter((request) => request.includes('job-2'))).toHaveLength(3);
    expect(page.result.current.error).toBeNull();
  });

  it('is read from its start for another owner, who sees nothing of the first one’s', async () => {
    serve([runningTurn(2)], [logOf(runningTurn(2), ['Alice’s'])]);
    let userId = 'alice';
    const wrapper = ({ children }: { children: ReactNode }) => (
      <AgentReadProvider userId={userId}>{children}</AgentReadProvider>
    );
    const page = open('job-2', { wrapper });
    await settle();
    await tell(textFrame(2, 2, 'And live'));
    const left = server.streams[0];
    serve([runningTurn(2)], [logOf(runningTurn(2), ['Bob’s'])]);
    forgetAsked();
    drawn = [];
    userId = 'bob';
    page.rerender({ id: 'job-2' });
    await settle(1_000);
    expect(left.isOpen()).toBe(false);
    expect(asked('steps')).toEqual(['job-2']);
    expect(drawn.slice(1)).toEqual(['nothing', 'job-2 running: Bob’s']);
    expect(server.streams.map(({ after }) => after)).toEqual(['2.1', '2.1']);
  });
});
