// @vitest-environment jsdom
import {
  answerOnce,
  asked,
  endedTurn,
  forgetAsked,
  hold,
  logOf,
  refusal,
  resetServer,
  server,
  textsOf,
} from '@/test/turnReads';
import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';
import type { AgentJobApi } from '@/lib/api/agents';
import { getAgentJobThread } from '@/lib/api/agents';
import { createAgentReadScope, type AgentReadScope } from '@/lib/api/agentReadScope';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import type { ShownTasks } from '@/lib/api/shownTasks';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { recordedJob } from '@/components/features/agents/adapt/recordedJob';
import { createReadsPace, REFUSED_REST_MS } from './readsPace';
import type { SidebarConversation } from './useConversationList';
import {
  AHEAD_RETRY_MS,
  createTasksAhead,
  STEP_PAGES_MAX,
  TASKS_AHEAD_MAX,
  type TasksAhead,
} from './tasksAhead';

const threadOf = (jobId: string) => `thread-${jobId.split('-')[0]}`;
const jobOf = (jobId: string) => server.jobs.find(({ id }) => id === jobId)!;

/** The server has the turn. Those of a conversation are named `a-1`, `a-2`. */
function has(id: string, fields: Partial<AgentJobApi> = {}): AgentJobApi {
  const job = endedTurn(Number(id.split('-')[1]), {
    id,
    thread_id: threadOf(id),
    title: `Task ${id}`,
    archived_at: null,
    current_attempt_id: null,
    ...fields,
  });
  server.jobs = [...server.jobs.filter((other) => other.id !== id), job];
  return job;
}

/** What was written in the turn, in an attempt of its own number. */
function says(jobId: string, attemptId: number, ...texts: string[]): void {
  const log = logOf({ ...jobOf(jobId), current_attempt_id: attemptId }, texts);
  server.attempts = [...server.attempts.filter((one) => one.attempt_id !== attemptId), log];
}

function row(jobId: string, minute = 0): SidebarConversation {
  const job = jobOf(jobId);
  return {
    key: job.thread_id,
    job: recordedJob(job),
    jobIds: [job.id],
    archived: Boolean(job.archived_at),
    lastActivityAt: new Date(Date.UTC(2026, 9, 1, 0, minute)).toISOString(),
  };
}

let reads: AgentReadScope;
let shownTasks: ShownTasks;
const keptTexts = (jobId: string) => {
  const kept = shownTasks.get(jobId);
  return kept && textsOf(kept.trajectory);
};

let ahead: TasksAhead;
/** Runs every read and pause to its end. */
const settle = () => vi.advanceTimersByTimeAsync(20_000);
async function read(rows: SidebarConversation[], openKey: string | null = null) {
  ahead.want(rows, openKey);
  await settle();
}

beforeEach(() => {
  vi.useFakeTimers();
  resetServer();
  reads = createAgentReadScope();
  shownTasks = reads.shownTasks;
  ahead = createTasksAhead(reads);
});
afterEach(() => {
  ahead.stop();
  vi.useRealTimers();
});

describe('the tasks read ahead', () => {
  it('are those with the newest activity, whole, without the one on screen', async () => {
    const names = Array.from({ length: TASKS_AHEAD_MAX + 3 }, (_, index) => `t${index}-1`);
    for (const [index, name] of names.entries()) {
      has(name);
      says(name, index + 1, `Said in ${name}`);
    }
    const rows = names.map((name, index) => row(name, index));
    const newest = names.at(-1)!;
    await read(rows, threadOf(newest));
    expect(shownTasks.get(newest)).toBeUndefined();
    const expected = names.slice(2, -1);
    expect(expected).toHaveLength(TASKS_AHEAD_MAX);
    for (const name of expected) {
      expect(keptTexts(name)).toEqual([`Said in ${name}`]);
      expect(shownTasks.get(name)).toMatchObject({ ended: true, job: { id: name } });
    }
    for (const name of names.slice(0, 2)) expect(shownTasks.get(name)).toBeUndefined();
    // Of these, the one with the oldest activity is the first to go.
    expect(shownTasks.recent(TASKS_AHEAD_MAX)).toEqual([...expected].reverse());
  });

  it('are not the archived ones', async () => {
    has('a-1', { archived_at: '2026-10-01T00:00:00Z' });
    await read([row('a-1')]);
    expect(server.requests).toEqual([]);
  });

  it('are read once while their turn stays the same, and two at a time', async () => {
    for (const name of ['a-1', 'b-1', 'c-1']) has(name);
    const rows = ['a-1', 'b-1', 'c-1'].map((name) => row(name));
    ahead.want(rows, null);
    ahead.want(rows, null);
    expect(asked('row')).toHaveLength(2);
    await settle();
    await read(rows);
    for (const part of ['row', 'thread', 'steps'] as const) expect(asked(part)).toHaveLength(3);
  });

  it('are read again from where they were once their turn has ended', async () => {
    has('a-1');
    says('a-1', 1, 'First');
    has('a-2', { state: 'running', conversation_state: 'running' });
    says('a-2', 2, 'Second');
    await read([row('a-2')]);
    expect(shownTasks.get('a-2')?.ended).toBe(false);

    has('a-2');
    says('a-2', 2, 'Second', 'Third');
    forgetAsked();
    await read([row('a-2')]);
    expect([...server.requests].sort()).toEqual([
      'row a-2',
      'steps a-2 after=1',
      'thread a-2 after=1',
    ]);
    expect(keptTexts('a-2')).toEqual(['First', 'Second', 'Third']);
    expect(shownTasks.get('a-2')?.ended).toBe(true);
  });

  it('go on to the turn that started since the list or the copy', async () => {
    has('a-1');
    says('a-1', 1, 'First');
    const before = row('a-1');
    has('a-2');
    says('a-2', 2, 'Second');
    await read([before]);
    expect(shownTasks.get('a-1')?.job.id).toBe('a-2');
    has('a-3');
    says('a-3', 3, 'Third');
    await read([row('a-3')]);
    expect(shownTasks.get('a-3')?.job.id).toBe('a-3');
    expect(keptTexts('a-3')).toEqual(['First', 'Second', 'Third']);
  });

  it('are whole although their steps come in several pages', async () => {
    has('a-1');
    for (const id of [1, 2, 3]) says('a-1', id, `Attempt ${id}`);
    server.pageSize = 1;
    await read([row('a-1')]);
    expect(keptTexts('a-1')).toEqual(['Attempt 1', 'Attempt 2', 'Attempt 3']);
  });

  it('leave a conversation with many pages of steps to its page', async () => {
    has('a-1');
    has('b-1');
    server.pageSize = 1;
    for (let id = 1; id <= STEP_PAGES_MAX + 1; id += 1) says('a-1', id, 'Long');
    await read([row('a-1', 1), row('b-1')]);
    expect(asked('steps').filter((request) => request.startsWith('a-1'))).toHaveLength(
      STEP_PAGES_MAX,
    );
    expect(shownTasks.get('a-1')).toBeUndefined();
    expect(shownTasks.get('b-1')).toBeDefined();
    forgetAsked();
    await read([row('a-1', 1)]);
    expect(server.requests).toEqual([]);
  });
});

describe('a conversation with too many pages of steps', () => {
  /** Has more than is read ahead, in attempts numbered from `from`. */
  function saysTooMuch(jobId: string, from = 1): void {
    server.pageSize = 1;
    for (let id = from; id <= from + STEP_PAGES_MAX; id += 1) says(jobId, id, `Long ${id}`);
  }
  /** Its page has read all of it, and the reader leaves. */
  async function leavePage(jobId: string): Promise<void> {
    const thread = (await getAgentJobThread(jobId))!;
    const trajectory = withRead(NO_TRAJECTORY, [...server.attempts].reverse());
    shownTasks.keep({ job: jobOf(jobId), thread, trajectory, ended: true, prompts: new Map() });
  }

  it('is left alone when its turn goes on', async () => {
    const steps: number[] = [];
    for (const state of ['queued', 'running', 'succeeded'] as const) {
      has('a-1', { state });
      saysTooMuch('a-1');
      forgetAsked();
      await read([row('a-1')]);
      steps.push(asked('steps').length);
    }
    has('a-2', { state: 'running' });
    forgetAsked();
    await read([row('a-2')]);
    expect([...steps, server.requests.length]).toEqual([STEP_PAGES_MAX, 0, 0, 0]);
  });

  it('is left alone after the list was closed and opened, or it was renamed', async () => {
    has('a-1');
    saysTooMuch('a-1');
    await read([row('a-1')]);
    forgetAsked();
    ahead.stop();
    ahead = createTasksAhead(reads);
    await read([row('a-1')]);
    has('a-1', { title: 'Renamed' });
    announceAgentSessionsChanged({ threadIds: ['thread-a'], title: 'Renamed' });
    await read([row('a-1')]);
    expect(server.requests).toEqual([]);
  });

  it('still goes on from the copy its page has left', async () => {
    has('a-1');
    saysTooMuch('a-1');
    await read([row('a-1')]);
    await leavePage('a-1');
    has('a-2');
    says('a-2', 9, 'New');
    forgetAsked();
    await read([row('a-2')]);
    expect(asked('steps')[0]).toBe(`a-2 after=${STEP_PAGES_MAX}`);
    expect(keptTexts('a-2')?.at(-1)).toBe('New');

    // Too much was added since that copy: it stays, and is not gone on from again.
    saysTooMuch('a-2', 10);
    has('a-3', { state: 'running' });
    forgetAsked();
    await read([row('a-3')]);
    expect(asked('steps')).toHaveLength(STEP_PAGES_MAX);
    has('a-3');
    forgetAsked();
    await read([row('a-3')]);
    expect(server.requests).toEqual([]);
    expect(keptTexts('a-3')?.at(-1)).toBe('New');
  });

  it('is not remembered for another owner', async () => {
    has('a-1');
    saysTooMuch('a-1');
    await read([row('a-1')]);
    ahead.stop();
    ahead = createTasksAhead(createAgentReadScope());
    forgetAsked();
    await read([row('a-1')]);
    expect(asked('steps')).toHaveLength(STEP_PAGES_MAX);
  });
});

describe('a task that changes while it is read ahead', () => {
  it('is read again when it was renamed', async () => {
    has('a-1');
    const steps = hold('steps');
    await read([row('a-1')]);
    has('a-1', { title: 'Renamed' });
    announceAgentSessionsChanged({ threadIds: ['thread-a'], title: 'Renamed' });
    await steps.release();
    await settle();
    expect(shownTasks.get('a-1')?.job.title).toBe('Renamed');
  });

  it('is read again when it was renamed on another device', async () => {
    has('a-1');
    const steps = hold('steps');
    await read([row('a-1')]);
    // The list has the new title; the read under way was answered with the old one.
    has('a-1', { title: 'Renamed' });
    ahead.want([row('a-1')], null);
    await steps.release();
    await settle();
    expect(shownTasks.get('a-1')?.job.title).toBe('Renamed');
    forgetAsked();
    await read([row('a-1')]);
    expect(server.requests).toEqual([]);
  });

  it('keeps the copy its page has left meanwhile', async () => {
    has('a-1');
    await read([row('a-1')]);
    const opened = shownTasks.get('a-1')!;
    has('a-2');
    const steps = hold('steps');
    await read([row('a-2')]);
    const left = { ...opened, job: jobOf('a-2') };
    shownTasks.keep(left);
    await steps.release();
    await settle();
    expect(shownTasks.get('a-2')).toBe(left);
  });

  it('is not kept once it was deleted, or the owner has gone', async () => {
    has('a-1');
    has('b-1');
    const steps = [hold('steps'), hold('steps')];
    await read([row('a-1', 1), row('b-1')]);
    shownTasks.changed('thread-a', { deleted: true });
    await steps[0].release();
    await settle();
    expect(shownTasks.get('a-1')).toBeUndefined();
    ahead.stop();
    shownTasks.clear();
    await steps[1].release();
    await settle();
    expect(shownTasks.get('b-1')).toBeUndefined();
    ahead.want([row('b-1')], null);
    expect(asked('row')).toHaveLength(2);
  });
});

describe('a read ahead that fails', () => {
  it('drops the copy of a task the server refuses, and goes on to the next', async () => {
    has('a-1', { state: 'running', conversation_state: 'running' });
    has('b-1');
    await read([row('a-1')]);
    expect(shownTasks.get('a-1')).toBeDefined();
    const ended = { ...row('a-1', 1), job: { ...row('a-1').job, state: 'done' as const } };
    server.jobs = [jobOf('b-1')];
    await read([ended, row('b-1')]);
    expect(shownTasks.get('a-1')).toBeUndefined();
    expect(shownTasks.get('b-1')).toBeDefined();
  });

  it('sends no more until the list changes, and leaves that task out for a while', async () => {
    const names = ['a-1', 'b-1', 'c-1', 'd-1'];
    for (const name of names) has(name);
    const rows = names.map((name, index) => row(name, names.length - index));
    answerOnce('row', refusal(503));
    await read(rows);
    expect(shownTasks.get('d-1')).toBeUndefined();
    await read(rows);
    expect(shownTasks.recent(5)).toEqual(['b-1', 'c-1', 'd-1']);
    vi.advanceTimersByTime(AHEAD_RETRY_MS);
    await read(rows);
    expect(shownTasks.get('a-1')).toBeDefined();
  });
});

// Each at a day of its own, long before the other tests: a refusal is remembered for a day.
describe('after an answer that there were too many requests', () => {
  it('no task is read for a while, whatever the browser has on record', async () => {
    vi.setSystemTime(Date.UTC(2020, 0, 1));
    has('a-1');
    has('b-1');
    answerOnce('row', refusal(429));
    await read([row('a-1')]);
    forgetAsked();
    await read([row('b-1')]);
    expect(server.requests).toEqual([]);
    await vi.advanceTimersByTimeAsync(REFUSED_REST_MS);
    expect(asked('row')).toEqual(['b-1']);
  });

  it('the further pages of a long log wait too', async () => {
    vi.setSystemTime(Date.UTC(2020, 0, 5));
    has('a-1');
    for (const id of [1, 2]) says('a-1', id, `Attempt ${id}`);
    server.pageSize = 1;
    const first = hold('steps');
    await read([row('a-1')]);
    createReadsPace().refused();
    await first.release();
    await settle();
    expect(asked('steps')).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(REFUSED_REST_MS);
    expect(asked('steps')).toHaveLength(2);
    expect(keptTexts('a-1')).toEqual(['Attempt 1', 'Attempt 2']);
  });
});
