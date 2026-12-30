// @vitest-environment jsdom
import {
  answerWith,
  asked,
  endedTurn,
  hold,
  liveTurn,
  logOf,
  refusal,
  resetServer,
  serve,
  server,
  settle,
  textsOf,
  unanswered,
} from '@/test/turnReads';
import { act, cleanup, renderHook } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentJobGitMetadata, type AgentThreadMessageApi } from '@/lib/api/agents';
import { PREFETCH_FRESH_MS, type AgentReadScope } from '@/lib/api/agentReadScope';
import { readAnswered } from '@/lib/api/serverReach';
import { APIError } from '@/lib/utils/errors';
import { AgentReadProvider, useAgentReads } from '@/components/features/agents/AgentReadProvider';
import { openTask, resetTaskOpenings } from '@/components/features/agents/taskOpening';
import type { AgentEvent, AgentJob } from '@/components/features/agents/types';
import { STEPS_WAIT_MS, useAgentJob } from './useAgentJob';

// What a page asks for when it opens a conversation, and what it draws of it when.

const first = endedTurn(1);
const second = endedTurn(2);

const reply = (turnNo: number, content: string): AgentThreadMessageApi => ({
  id: turnNo,
  job_id: `job-${turnNo}`,
  role: 'assistant',
  content,
  created_at: null,
});

const written = (events: AgentEvent[]) =>
  events.flatMap((event) => (event.kind === 'message' ? [event.text] : []));

/** Each turn's replies on the page: those in its steps, or `stored:` while it reads them. */
function repliesOf(job: AgentJob): string[][] {
  const stored = (messages: AgentJob['threadMessages'] = []) =>
    messages.filter(({ role }) => role === 'assistant').map(({ content }) => `stored: ${content}`);
  const turns = (job.historyTurns ?? []).map(({ events, messages }) => {
    const said = written(events);
    return said.length > 0 ? said : stored(messages);
  });
  const own = written(job.events);
  const earlier = (job.historyTurns ?? []).flatMap(({ messages }) => messages.map(({ id }) => id));
  const rest = (job.threadMessages ?? []).filter(({ id }) => !earlier.includes(id));
  return [...turns, own.length > 0 ? own : stored(rest)];
}

/** Every state of the conversation that was drawn, one after another. */
let drawn: string[][][];

function open(jobId: string, options?: Parameters<typeof useAgentJob>[1]) {
  drawn = [];
  return renderHook(
    ({ id }) => {
      const page = useAgentJob(id, options);
      const now = page.job && repliesOf(page.job);
      if (now && JSON.stringify(now) !== JSON.stringify(drawn.at(-1))) drawn.push(now);
      return page;
    },
    { initialProps: { id: jobId } },
  );
}

beforeEach(() => {
  resetServer();
  resetTaskOpenings();
  vi.mocked(getAgentJobGitMetadata).mockClear();
  vi.useFakeTimers();
  serve([first, second], [logOf(first, ['One']), logOf(second, ['Two', 'Three'])]);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('a conversation that opens', () => {
  it('asks once for its row, its turns and its steps, together, and draws them in one step', async () => {
    const { result } = open('job-2');
    await act(async () => {});
    expect(server.requests.slice(0, 3).sort()).toEqual([
      'row job-2',
      'steps job-2',
      'thread job-2 anchor=true',
    ]);
    await settle();
    expect(drawn).toEqual([[['One'], ['Two', 'Three']]]);
    expect(result.current.loading).toBe(false);
    expect(result.current.threadJobs.map(({ id }) => id)).toEqual(['job-1', 'job-2']);
    await settle(60_000);
    expect(server.requests).toHaveLength(3);
  });

  it('draws nothing of the steps before the turns are read', async () => {
    const thread = hold('thread');
    const { result } = open('job-2');
    await settle(STEPS_WAIT_MS * 2);
    expect(result.current.job).toBeNull();
    await thread.release();
    expect(drawn).toEqual([[['One'], ['Two', 'Three']]]);
  });

  it('waits a moment for the steps, and shows the stored replies until they are here', async () => {
    server.messages = [reply(1, 'One'), reply(2, 'Three')];
    const steps = hold('steps');
    const { result } = open('job-2');
    await settle(STEPS_WAIT_MS - 1);
    expect(result.current.job).toBeNull();
    await settle(1);
    expect(drawn).toEqual([[['stored: One'], ['stored: Three']]]);
    expect(result.current.loading).toBe(true);
    await steps.release();
    expect(drawn.at(-1)).toEqual([['One'], ['Two', 'Three']]);
    expect(drawn).toHaveLength(2);
    expect(result.current.loading).toBe(false);
    expect(asked('steps')).toHaveLength(1);
  });

  it('draws older steps as their pages come, the newest turns complete before the others', async () => {
    const third = endedTurn(3);
    serve([first, second, third], [...server.attempts, logOf(third, ['Four'])]);
    server.messages = [reply(1, 'One'), reply(2, 'Three'), reply(3, 'Four')];
    server.pageSize = 1;
    const pages = [hold('steps'), hold('steps'), hold('steps')];
    const { result } = open('job-3');
    await pages[0].release();
    // Another attempt of the oldest turn on the page may be on the next one.
    expect(drawn).toEqual([[['stored: One'], ['stored: Three'], ['stored: Four']]]);
    await pages[1].release();
    expect(drawn.at(-1)).toEqual([['stored: One'], ['stored: Three'], ['Four']]);
    expect(result.current.loading).toBe(true);
    await pages[2].release();
    expect(drawn.at(-1)).toEqual([['One'], ['Two', 'Three'], ['Four']]);
    expect(result.current.loading).toBe(false);
    expect(asked('steps')).toEqual(['job-3', 'job-3 before=3.0.0', 'job-3 before=2.0.0']);
  });

  it('has the whole of an attempt that no page could hold', async () => {
    const long = logOf(second, ['Two', 'Three']);
    server.messages = [reply(2, 'Three')];
    const parts = [hold('steps'), hold('steps')];
    const { result } = open('job-2');
    await parts[0].release(() => ({
      attempts: [{ ...long, spans: long.spans.slice(0, 1) }],
      next: '2.1.2',
    }));
    expect(drawn.at(-1)).toEqual([[], ['stored: Three']]);
    await parts[1].release(() => ({
      attempts: [{ ...long, spans: long.spans.slice(1) }, logOf(first, ['One'])],
      next: null,
    }));
    expect(drawn.at(-1)).toEqual([['One'], ['Two', 'Three']]);
    expect(textsOf(result.current.trajectory)).toEqual(['One', 'Two', 'Three']);
  });

  it('reads on when its turn ended after its steps were read and before its row was', async () => {
    const running = liveTurn({
      id: 'job-2',
      thread_id: 'thread',
      turn_no: 2,
      current_attempt_id: 2,
    });
    serve([first, running], [logOf(first, ['One']), logOf(running, ['Two'])]);
    const row = hold('row');
    const thread = hold('thread');
    open('job-2');
    await settle();
    serve([first, second], [logOf(first, ['One']), logOf(second, ['Two', 'Last words'])]);
    await thread.release();
    await row.release();
    expect(drawn.at(-1)).toEqual([['One'], ['Two', 'Last words']]);
    expect(asked('steps')).toEqual(['job-2', 'job-2 after=1']);
    expect(asked('row')).toHaveLength(1);
    expect(server.streams).toHaveLength(0);
  });

  it('reads on when its turn began and ended after its steps were read', async () => {
    serve(
      [first, { ...second, state: 'queued', current_attempt_id: null }],
      [logOf(first, ['One'])],
    );
    const row = hold('row');
    open('job-2');
    await settle();
    serve([first, second], [logOf(first, ['One']), logOf(second, ['Two'])]);
    await row.release();
    expect(drawn.at(-1)).toEqual([['One'], ['Two']]);
    expect(asked('steps')).toHaveLength(2);
  });

  it('reads the steps of a turn once while it waits for the one before it', async () => {
    const before = { ...first, state: 'running', conversation_state: 'running' } as const;
    const waiting = { ...second, state: 'queued', current_attempt_id: null } as const;
    serve([before, waiting], [logOf(before, ['One'])]);
    open('job-2');
    await settle();
    expect(drawn.at(-1)).toEqual([['One'], []]);
    expect(asked('steps')).toEqual(['job-2']);
  });

  it('does not ask for steps that no turn has', async () => {
    const cancelled = { ...first, state: 'cancelled', current_attempt_id: null } as const;
    serve([cancelled]);
    const { result } = open('job-1');
    await settle();
    expect(result.current.loading).toBe(false);
    expect(asked('steps')).toHaveLength(1);
  });
});

describe('a conversation that was read ahead', () => {
  /** Opens the task with the owner's reads, which `before` has used. */
  async function openAfter(before: (reads: AgentReadScope) => void) {
    let reads!: AgentReadScope;
    const wrapper = ({ children }: { children: ReactNode }) => (
      <AgentReadProvider userId="alice">{children}</AgentReadProvider>
    );
    const page = renderHook(
      ({ id }) => {
        reads = useAgentReads();
        return useAgentJob(id);
      },
      { initialProps: { id: '' }, wrapper },
    );
    before(reads);
    await settle(PREFETCH_FRESH_MS / 2);
    const ahead = server.requests.length;
    page.rerender({ id: 'job-2' });
    await settle();
    expect(textsOf(page.result.current.trajectory)).toEqual(['One', 'Two', 'Three']);
    expect(page.result.current.loading).toBe(false);
    return { ahead, all: server.requests.length };
  }

  it('by the click that opens it is not asked for again', async () => {
    const asks = await openAfter((reads) => reads.prefetch('job-2', { opening: true }));
    expect(asks).toEqual({ ahead: 3, all: 3 });
  });

  it('for a mouse that rested is asked for again while no pushes say that it stands', async () => {
    const asks = await openAfter((reads) => reads.prefetch('job-2'));
    expect(asks).toEqual({ ahead: 2, all: 5 });
  });
});

describe('steps that cannot be read', () => {
  it('are asked for once more behind the conversation', async () => {
    server.messages = [reply(1, 'One'), reply(2, 'Three')];
    const failed = hold('steps');
    const again = hold('steps');
    const { result } = open('job-2');
    await failed.release(() => Promise.reject(new APIError('NETWORK_ERROR', 'offline')));
    expect(drawn).toEqual([[['stored: One'], ['stored: Three']]]);
    expect(result.current.error).toBeNull();
    await again.release();
    expect(drawn.at(-1)).toEqual([['One'], ['Two', 'Three']]);
    expect(asked('steps')).toHaveLength(2);
  });

  it('leave every stored reply, and say so', async () => {
    server.messages = [reply(1, 'One'), reply(2, 'Three')];
    server.pageSize = 1;
    const { result } = open('job-2');
    answerWith('steps', ({ query }) =>
      query.has('before') ? refusal(500)() : { attempts: [logOf(second, ['Two'])], next: '2.0.0' },
    );
    await settle();
    expect(result.current.loading).toBe(false);
    expect(result.current.error).toBe('Refused with 500');
    expect(drawn).toEqual([[['stored: One'], ['stored: Three']]]);

    answerWith('steps', () => ({ attempts: [...server.attempts].reverse(), next: null }));
    act(() => result.current.reload());
    await settle();
    expect(result.current.error).toBeNull();
    expect(drawn.at(-1)).toEqual([['One'], ['Two', 'Three']]);
  });

  it.each([403, 404])('take the task away when the server answers %i', async (status) => {
    const steps = hold('steps');
    const { result } = open('job-2');
    await settle(STEPS_WAIT_MS);
    expect(result.current.job).not.toBeNull();
    answerWith('steps', refusal(status));
    await steps.release(refusal(status));
    expect(result.current.job === null).toBe(status === 404);
    // A task that is not there has no message to retry.
    expect(result.current.error === null).toBe(status === 404);
  });
});

describe('a page that is left', () => {
  it('stops reading, and asks for nothing more', async () => {
    server.pageSize = 1;
    const older = hold('steps');
    answerWith('steps', unanswered);
    const { unmount } = open('job-2');
    await settle(STEPS_WAIT_MS);
    unmount();
    expect(older.isLeft()).toBe(true);
    await older.release();
    await settle(60_000);
    expect(server.requests).toHaveLength(3);
  });

  it('draws and reads nothing more once the owner has clicked another task', async () => {
    const row = hold('row');
    const steps = hold('steps');
    const { result } = open('job-2');
    // Before this task's row has answered, and before the route has moved.
    act(() => openTask({ jobId: 'ajob_next', title: 'Next task' }));
    await row.release();
    await settle(STEPS_WAIT_MS);
    expect(getAgentJobGitMetadata).not.toHaveBeenCalled();
    expect(result.current.job).toBeNull();
    // The page draws the next task's opening; "not found" must not show under it.
    expect(result.current.loading).toBe(true);
    expect(steps.isLeft()).toBe(true);
  });

  it('reads a task whose own opening is the one under way', async () => {
    act(() => openTask({ jobId: 'job-2', title: 'Fix it' }));
    const { result } = open('job-2');
    await settle();
    expect(result.current.job?.id).toBe('job-2');
    expect(result.current.loading).toBe(false);
  });

  it('reads a task reached while an earlier opening of another never settled', async () => {
    // Clicked, then left with the browser's Back before its page mounted.
    act(() => openTask({ jobId: 'ajob_abandoned', title: 'Abandoned' }));
    const { result } = open('job-2');
    await settle();
    expect(result.current.job?.id).toBe('job-2');
  });
});

describe('an address that names an earlier turn', () => {
  it('opens the newest one, and shows and reads nothing more of the earlier', async () => {
    const steps = hold('steps');
    const onNewerTurn = vi.fn();
    const { result, rerender } = open('job-1', { onNewerTurn });
    await settle();
    expect(onNewerTurn).toHaveBeenCalledExactlyOnceWith('job-2');
    // A conversation that ends at the first turn must not be drawn while its totals count the
    // follow-up.
    expect(result.current.job).toBeNull();
    expect(result.current.loading).toBe(true);
    expect(steps.isLeft()).toBe(true);
    expect(getAgentJobGitMetadata).not.toHaveBeenCalled();

    rerender({ id: 'job-2' });
    await settle();
    expect(drawn).toEqual([[['One'], ['Two', 'Three']]]);
    expect(result.current.job?.id).toBe('job-2');
    expect(result.current.job?.prompt).toBe('Question 2');
    expect(result.current.job?.historyTurns?.map(({ jobId }) => jobId)).toEqual(['job-1']);
    expect(getAgentJobGitMetadata).toHaveBeenCalledExactlyOnceWith('job-2');
    expect(onNewerTurn).toHaveBeenCalledOnce();
    expect(asked('steps')).toEqual(['job-1', 'job-2']);
  });

  it('shows the turns of a long conversation as opening the newest does', async () => {
    serve(Array.from({ length: 40 }, (_, at) => endedTurn(at + 1)));
    // An anchored page holds the selected turn and the nine before it.
    answerWith('thread', ({ jobId }) => {
      const selected = Number(jobId.slice('job-'.length));
      const jobs = server.jobs.slice(Math.max(0, selected - 10), selected);
      return {
        thread_id: 'thread',
        jobs,
        messages: [],
        current_job_id: 'job-40',
        next_cursor: selected > 10 ? 'older' : null,
        sync_cursor: 'tail',
      };
    });
    const newest = Array.from({ length: 9 }, (_, at) => `job-${at + 31}`);
    const fresh = open('job-40', { onNewerTurn: vi.fn() });
    await settle();
    expect(fresh.result.current.job?.historyTurns?.map(({ jobId }) => jobId)).toEqual(newest);
    fresh.unmount();

    const { result, rerender } = open('job-1', { onNewerTurn: vi.fn() });
    await settle();
    rerender({ id: 'job-40' });
    await settle();
    // The first turn, read only to find the newest, is not kept above turn 31.
    expect(result.current.job?.historyTurns?.map(({ jobId }) => jobId)).toEqual(newest);
    expect(result.current.threadJobs.map(({ id }) => id)).toEqual([...newest, 'job-40']);
    expect(result.current.history?.hasOlder).toBe(true);
  });

  it('stays there for a reader that does not ask to move', async () => {
    const { result } = open('job-1');
    await settle();
    expect(result.current.loading).toBe(false);
    expect(result.current.job?.id).toBe('job-1');
  });
});

it('goes back through a long conversation on demand, and keeps what it has over a reload', async () => {
  const turns = [1997, 1998, 1999, 2000].map((turnNo) => endedTurn(turnNo));
  serve(turns);
  answerWith('thread', ({ query }) => ({
    thread_id: 'thread',
    jobs: query.has('cursor') ? turns.slice(0, 2) : turns.slice(2),
    messages: [],
    next_cursor: query.has('cursor') ? 'even-older' : query.has('after') ? null : 'older',
    sync_cursor: 'tail',
  }));
  const { result } = open('job-2000');
  await settle();
  expect(result.current.threadJobs).toHaveLength(2);
  act(() => result.current.history?.loadOlder());
  await settle();
  expect(result.current.job?.historyTurns?.map(({ turnNo }) => turnNo)).toEqual([1997, 1998, 1999]);
  act(() => result.current.reload());
  await settle();
  expect(result.current.threadJobs).toHaveLength(4);
  expect(result.current.history?.hasOlder).toBe(true);
  expect(asked('thread')).toEqual([
    'job-2000 anchor=true',
    'job-2000 cursor=older',
    'job-2000 after=tail',
  ]);
});

describe('a turn that cannot be read', () => {
  it('is not found, and no failure to retry, when it is not there', async () => {
    // The same refusal for a turn that never existed, was deleted, or is another account's.
    const { result } = open('ajob_other_account');
    await settle();
    expect(result.current.loading).toBe(false);
    expect(result.current.job).toBeNull();
    expect(result.current.error).toBeNull();
  });

  it('leaves the page once a refresh finds it gone', async () => {
    const { result } = open('job-2');
    await settle();
    expect(result.current.job?.id).toBe('job-2');
    serve([]);
    act(() => result.current.reload());
    await settle();
    expect(result.current.job).toBeNull();
    expect(result.current.loading).toBe(false);
    expect(result.current.error).toBeNull();
  });

  it('says of any other failure what a retry can get past', async () => {
    answerWith('row', () => new Response('<html>', { status: 500 }));
    const { result } = open('job-2');
    await settle();
    expect(result.current.loading).toBe(false);
    expect(result.current.job).toBeNull();
    expect(result.current.error).toBe('could not load the task');
  });

  it('is still loading while the edge answers in the server’s place, and then read', async () => {
    answerWith('row', refusal(503, { json: false }));
    const { result } = open('job-2');
    await settle(10_000);
    expect(result.current.loading).toBe(true);
    expect(result.current.job).toBeNull();
    expect(result.current.error).toBeNull();

    answerWith('row');
    act(() => readAnswered());
    await settle();
    expect(result.current.loading).toBe(false);
    expect(drawn).toEqual([[['One'], ['Two', 'Three']]]);
  });
});
