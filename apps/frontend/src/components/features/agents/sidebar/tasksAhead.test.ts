// @vitest-environment jsdom
import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';
import { event } from '@/test/agentStreamTestHelpers';
import { liveTurn } from '@/test/turnReads';
import {
  getAgentJob,
  getAgentJobThread,
  listAgentThreadEvents,
  type AgentJobApi,
  type AgentThreadEventApi,
} from '@/lib/api/agents';
import { createAgentReadScope } from '@/lib/api/agentReadScope';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import type { ShownTasks } from '@/lib/api/shownTasks';
import { APIError } from '@/lib/utils/errors';
import { recordedJob } from '@/components/features/agents/adapt/recordedJob';
import { createReadsPace, REFUSED_REST_MS } from './readsPace';
import type { SidebarConversation } from './useConversationList';
import {
  AHEAD_RETRY_MS,
  createTasksAhead,
  EVENT_PAGES_MAX,
  TASKS_AHEAD_MAX,
  type TasksAhead,
} from './tasksAhead';

const PAGE = 1_000;
const threadOf = (jobId: string) => `thread-${jobId.split('-')[0]}`;

/** What the server has, by turn. The turns of a conversation are named `a-1`, `a-2`. */
const jobs = new Map<string, AgentJobApi>();
const logs = new Map<string, AgentThreadEventApi[]>();

function has(id: string, fields: Partial<AgentJobApi> = {}): AgentJobApi {
  const job = liveTurn({
    id,
    thread_id: threadOf(id),
    title: `Task ${id}`,
    state: 'succeeded',
    conversation_state: 'idle',
    archived_at: null,
    turn_no: Number(id.split('-')[1]),
    ...fields,
  });
  jobs.set(id, job);
  return job;
}
const turnsOf = (threadId: string) =>
  [...jobs.values()].filter((job) => job.thread_id === threadId);
const says = (jobId: string, id: number, text: string) => {
  const log = logs.get(threadOf(jobId)) ?? [];
  const turnNo = jobs.get(jobId)!.turn_no;
  const row = { ...event(id, 'message', { text }), job_id: jobId, turn_no: turnNo };
  logs.set(threadOf(jobId), [...log, row]);
};

function row(jobId: string, minute = 0): SidebarConversation {
  const job = jobs.get(jobId)!;
  return {
    key: job.thread_id,
    job: recordedJob(job),
    jobIds: [job.id],
    archived: Boolean(job.archived_at),
    lastActivityAt: new Date(Date.UTC(2026, 9, 1, 0, minute)).toISOString(),
  };
}

let shownTasks: ShownTasks;
const textsOf = (jobId: string) =>
  shownTasks.get(jobId)?.events.map(({ payload }) => String(payload?.text));

let ahead: TasksAhead;
/** Runs every read and pause to its end. */
const settle = () => vi.advanceTimersByTimeAsync(20_000);
async function read(rows: SidebarConversation[], openKey: string | null = null) {
  ahead.want(rows, openKey);
  await settle();
}

beforeEach(() => {
  vi.useFakeTimers();
  jobs.clear();
  logs.clear();
  vi.mocked(getAgentJob)
    .mockReset()
    .mockImplementation(async (id) => {
      const job = jobs.get(id);
      if (!job) throw new APIError('not_found', 'Not found', 404);
      return job;
    });
  vi.mocked(getAgentJobThread)
    .mockReset()
    .mockImplementation(async (id) => {
      const rows = turnsOf(threadOf(id));
      const newest = rows.at(-1)?.id;
      const page = { thread_id: threadOf(id), jobs: rows, messages: [], current_job_id: newest };
      return { ...page, sync_cursor: 'as-of-now' } as never;
    });
  vi.mocked(listAgentThreadEvents)
    .mockReset()
    .mockImplementation(async (id, after = 0) => {
      const log = logs.get(threadOf(id)) ?? [];
      const events = log.filter((item) => item.id > after).slice(0, PAGE);
      return {
        events,
        next_cursor: events.at(-1)?.id ?? after,
        has_more: events.length === PAGE,
      };
    });
  const reads = createAgentReadScope();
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
      expect(textsOf(name)).toEqual([`Said in ${name}`]);
      expect(shownTasks.get(name)).toMatchObject({ ended: true, job: { id: name } });
    }
    for (const name of names.slice(0, 2)) expect(shownTasks.get(name)).toBeUndefined();
    // Of these, the one with the oldest activity is the first to go.
    expect(shownTasks.recent(TASKS_AHEAD_MAX)).toEqual([...expected].reverse());
  });

  it('are not the archived ones', async () => {
    has('a-1', { archived_at: '2026-10-01T00:00:00Z' });
    await read([row('a-1')]);
    expect(getAgentJob).not.toHaveBeenCalled();
  });

  it('are read once while their turn stays the same, and two at a time', async () => {
    for (const name of ['a-1', 'b-1', 'c-1']) has(name);
    const rows = ['a-1', 'b-1', 'c-1'].map((name) => row(name));
    ahead.want(rows, null);
    ahead.want(rows, null);
    expect(getAgentJob).toHaveBeenCalledTimes(2);
    await settle();
    await read(rows);
    expect(getAgentJob).toHaveBeenCalledTimes(3);
    expect(getAgentJobThread).toHaveBeenCalledTimes(3);
    expect(listAgentThreadEvents).toHaveBeenCalledTimes(3);
  });

  it('are read again from where they were once their turn has ended', async () => {
    has('a-1');
    says('a-1', 1, 'First');
    has('a-2', { state: 'running', conversation_state: 'running' });
    says('a-2', 2, 'Second');
    await read([row('a-2')]);
    expect(shownTasks.get('a-2')).toMatchObject({ ended: false, after: 1 });

    has('a-2', { state: 'succeeded' });
    says('a-2', 3, 'Third');
    vi.mocked(getAgentJobThread).mockClear();
    vi.mocked(listAgentThreadEvents).mockClear();
    await read([row('a-2')]);
    expect(getAgentJobThread).toHaveBeenCalledExactlyOnceWith('a-2', { after: 'as-of-now' });
    expect(vi.mocked(listAgentThreadEvents).mock.calls.map(([, after]) => after)).toEqual([1]);
    expect(textsOf('a-2')).toEqual(['First', 'Second', 'Third']);
    expect(shownTasks.get('a-2')).toMatchObject({ ended: true, after: 3 });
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
    expect(textsOf('a-3')).toEqual(['First', 'Second', 'Third']);
  });

  it('leave a log of many pages to its page', async () => {
    has('a-1');
    has('b-1');
    const long = Array.from({ length: PAGE * EVENT_PAGES_MAX + 1 }, (_, index) => index + 1);
    logs.set(
      'thread-a',
      long.map((id) => ({ ...event(id, 'message', {}), job_id: 'a-1', turn_no: 1 })),
    );
    await read([row('a-1', 1), row('b-1')]);
    expect(shownTasks.get('a-1')).toBeUndefined();
    expect(shownTasks.get('b-1')).toBeDefined();
    await read([row('a-1', 1)]);
    expect(getAgentJob).toHaveBeenCalledTimes(2);
  });
});

describe('a task that changes while it is read ahead', () => {
  /** Holds the events of the read under way, and returns what answers it. */
  function holdEvents() {
    let answer = () => {};
    vi.mocked(listAgentThreadEvents).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          answer = () => resolve({ events: [], next_cursor: 0, has_more: false });
        }),
    );
    return () => answer();
  }

  it('is read again when it was renamed', async () => {
    has('a-1');
    const answer = holdEvents();
    await read([row('a-1')]);
    has('a-1', { title: 'Renamed' });
    announceAgentSessionsChanged({ threadIds: ['thread-a'], title: 'Renamed' });
    answer();
    await settle();
    expect(shownTasks.get('a-1')?.job.title).toBe('Renamed');
  });

  it('is read again when it was renamed on another device', async () => {
    has('a-1');
    const answer = holdEvents();
    await read([row('a-1')]);
    // The list has the new title; the read under way was answered with the old one.
    has('a-1', { title: 'Renamed' });
    ahead.want([row('a-1')], null);
    answer();
    await settle();
    expect(shownTasks.get('a-1')?.job.title).toBe('Renamed');
    vi.mocked(getAgentJob).mockClear();
    await read([row('a-1')]);
    expect(getAgentJob).not.toHaveBeenCalled();
  });

  it('keeps the copy its page has left meanwhile', async () => {
    has('a-1');
    await read([row('a-1')]);
    const opened = shownTasks.get('a-1')!;
    has('a-2');
    const answer = holdEvents();
    await read([row('a-2')]);
    const left = { ...opened, job: jobs.get('a-2')! };
    shownTasks.keep(left);
    answer();
    await settle();
    expect(shownTasks.get('a-2')).toBe(left);
  });

  it('is not kept once it was deleted, or the owner has gone', async () => {
    has('a-1');
    has('b-1');
    const answers = [holdEvents(), holdEvents()];
    await read([row('a-1', 1), row('b-1')]);
    shownTasks.changed('thread-a', { deleted: true });
    answers[0]();
    await settle();
    expect(shownTasks.get('a-1')).toBeUndefined();
    ahead.stop();
    shownTasks.clear();
    answers[1]();
    await settle();
    expect(shownTasks.get('b-1')).toBeUndefined();
    ahead.want([row('b-1')], null);
    expect(getAgentJob).toHaveBeenCalledTimes(2);
  });
});

describe('a read ahead that fails', () => {
  it('drops the copy of a task the server refuses, and goes on to the next', async () => {
    has('a-1', { state: 'running', conversation_state: 'running' });
    has('b-1');
    await read([row('a-1')]);
    expect(shownTasks.get('a-1')).toBeDefined();
    const ended = { ...row('a-1', 1), job: { ...row('a-1').job, state: 'done' as const } };
    jobs.delete('a-1');
    await read([ended, row('b-1')]);
    expect(shownTasks.get('a-1')).toBeUndefined();
    expect(shownTasks.get('b-1')).toBeDefined();
  });

  it('sends no more until the list changes, and leaves that task out for a while', async () => {
    const names = ['a-1', 'b-1', 'c-1', 'd-1'];
    for (const name of names) has(name);
    const rows = names.map((name, index) => row(name, names.length - index));
    vi.mocked(getAgentJob).mockRejectedValueOnce(new APIError('busy', 'Busy', 503));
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
    vi.mocked(getAgentJob).mockRejectedValueOnce(new APIError('busy', 'Too many', 429));
    await read([row('a-1')]);
    vi.mocked(getAgentJob).mockClear();
    await read([row('b-1')]);
    expect(getAgentJob).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(REFUSED_REST_MS);
    expect(getAgentJob).toHaveBeenCalledWith('b-1');
  });

  it('the further pages of a long log wait too', async () => {
    vi.setSystemTime(Date.UTC(2020, 0, 5));
    has('a-1');
    for (let id = 1; id <= PAGE + 1; id += 1) says('a-1', id, `Line ${id}`);
    const answer = vi.mocked(listAgentThreadEvents).getMockImplementation()!;
    vi.mocked(listAgentThreadEvents).mockImplementationOnce(async (...asked) => {
      createReadsPace().refused();
      return answer(...asked);
    });
    await read([row('a-1')]);
    expect(listAgentThreadEvents).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(REFUSED_REST_MS);
    expect(listAgentThreadEvents).toHaveBeenCalledTimes(2);
    expect(textsOf('a-1')).toHaveLength(PAGE + 1);
  });
});
