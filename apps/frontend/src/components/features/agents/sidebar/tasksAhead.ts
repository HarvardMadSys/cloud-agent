// Reads the conversations the reader is likely to open next before they are opened, so that a first
// click on one shows it at once, as going back to one does. The task list loads this file when the
// browser is idle (`sidebar/useTasksAhead.ts`), so the first page does not wait for it.

import {
  endsEvents,
  getAgentJob,
  getAgentJobThread,
  listAgentThreadEvents,
  type AgentJobApi,
  type AgentThreadApi,
  type AgentThreadEventApi,
} from '@/lib/api/agents';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import type { AgentReadScope } from '@/lib/api/agentReadScope';
import type { ShownTask } from '@/lib/api/shownTasks';
import { APIError } from '@/lib/utils/errors';
import { isActiveJobState } from '@/components/features/agents/conversationJob';
import { mergeEventRows } from '@/components/features/agents/conversation/eventLog';
import {
  createThreadHistoryReader,
  resumeAfter,
} from '@/components/features/agents/conversation/threadHistory';
import { isForbidden, isMissing } from '@/components/features/agents/readFailures';
import { createReadsPace, READS_PER_TASK } from './readsPace';
import type { SidebarConversation } from './useConversationList';

/** How many of the conversations with the newest activity are read ahead. */
export const TASKS_AHEAD_MAX = 12;
/** A log with more pages of events than this, of 1,000 or about 4 MB each, is left to its page. */
export const EVENT_PAGES_MAX = 4;
/** How many are read at a time, so that the page's own reads find a free connection. */
const AT_ONCE = 2;
/** The pause after each. */
export const AHEAD_PAUSE_MS = 100;
/** How long one whose read failed is passed over, so that it does not hold up the others. */
export const AHEAD_RETRY_MS = 30_000;

/**
 * The events after `after`, or null when there are more than are read ahead. `room` holds back
 * each page after the first, which `READS_PER_TASK` has no room for.
 */
async function eventsAfter(
  jobId: string,
  after: number,
  room: () => Promise<void>,
  signal: AbortSignal,
): Promise<AgentThreadEventApi[] | null> {
  const events: AgentThreadEventApi[] = [];
  let cursor = after;
  for (let page = 0; page < EVENT_PAGES_MAX; page += 1) {
    if (page) await room();
    const read = await listAgentThreadEvents(jobId, cursor, signal);
    signal.throwIfAborted();
    events.push(...read.events);
    if (endsEvents(read, cursor)) return events;
    cursor = read.next_cursor;
  }
  return null;
}

/** The newest turn's row, once it is known which turn that is. */
function newestRow(job: AgentJobApi, thread: AgentThreadApi): AgentJobApi {
  const newest = thread.current_job_id;
  return (newest && newest !== job.id && thread.jobs.find((row) => row.id === newest)) || job;
}

/**
 * The conversation at its newest turn, as its page would have it when the reader leaves. Of one
 * that is `kept`, only what was added since is read. Null when there is nothing to keep.
 */
async function readTask(
  jobId: string,
  kept: ShownTask | undefined,
  room: () => Promise<void>,
  signal: AbortSignal,
): Promise<ShownTask | null> {
  const row = getAgentJob(jobId);
  // Not the scope's reads, which may be held for a page that is opening.
  const history = createThreadHistoryReader(
    { getAgentJob: (id) => (id === jobId ? row : getAgentJob(id)), getAgentJobThread },
    kept && { jobId: kept.job.id, thread: kept.thread },
  );
  // The rows before the events: a turn stores every event before it ends, so events read after a
  // row that says it ended are all of them.
  const [asked, thread] = await Promise.all([row, history.read(jobId)]);
  signal.throwIfAborted();
  if (!thread) return null;
  const job = newestRow(asked, thread);
  const held = kept?.thread.thread_id === thread.thread_id ? kept : undefined;
  const added = await eventsAfter(job.id, held?.after ?? 0, room, signal);
  if (!added) return null;
  const events = mergeEventRows(held?.events ?? [], added);
  const same = held?.job.id === job.id && held.job.state === job.state;
  return {
    job,
    thread,
    events,
    after: resumeAfter(events, [job, ...thread.jobs]),
    ended: !isActiveJobState(job.state),
    prompts: new Map(held?.prompts).set(job.id, job.task_prompt),
    gitMetadata: same ? held.gitMetadata : undefined,
  };
}

/** The conversations to read ahead: those with the newest activity, but not the one on screen. */
function nextTasks(
  rows: Iterable<SidebarConversation>,
  openKey: string | null,
): SidebarConversation[] {
  return [...rows]
    .filter((row) => !row.archived && row.key !== openKey)
    .sort((a, b) => (b.lastActivityAt ?? '').localeCompare(a.lastActivityAt ?? ''))
    .slice(0, TASKS_AHEAD_MAX);
}

/** What of a row a kept copy shows. */
const shownOf = ({ job }: SidebarConversation) => `${job.id} ${job.state} ${job.title}`;

/** Whether the kept copy has the row's title and its turn, and that turn no further on there. */
function upToDate(kept: ShownTask | undefined, { job }: SidebarConversation): boolean {
  if (kept?.job.id !== job.id || kept.job.title !== job.title) return false;
  return isActiveJobState(job.state)
    ? kept.job.state === job.state
    : !isActiveJobState(kept.job.state);
}

export interface TasksAhead {
  /** The task list has changed: reads what of it is not kept, or was kept at an earlier turn. */
  want: (rows: Iterable<SidebarConversation>, openKey: string | null) => void;
  /** Sends no more, and drops what is under way. */
  stop: () => void;
}

/**
 * These are the reads a page opens with, kept in the owner's `shownTasks`. None marks
 * a conversation read, wakes its sandbox or opens its stream: the page does that, and reads the
 * task again.
 */
export function createTasksAhead(reads: AgentReadScope): TasksAhead {
  const { shownTasks } = reads;
  const controller = new AbortController();
  const { signal } = controller;
  const pace = createReadsPace();
  let waiting: SidebarConversation[] = [];
  let working = 0;
  /** What each row showed when it was last read, so that one that cannot be kept is read once. */
  const readAt = new Map<string, string>();
  /** Until when a conversation whose read failed is passed over. */
  const failedUntil = new Map<string, number>();
  /** The conversations being read that were not changed in this tab since. */
  const unchanged = new Set<string>();
  const unsubscribe = onAgentSessionsChanged(({ threadIds }) => {
    for (const threadId of threadIds) {
      unchanged.delete(threadId);
      readAt.delete(threadId);
    }
  });

  /** The copy a read of the row's conversation goes on from, and whether there is one to make. */
  function look(row: SidebarConversation): { kept: ShownTask | undefined; behind: boolean } {
    shownTasks.addTurn(row.key, row.job.id);
    const kept = shownTasks.get(row.job.id);
    const passed = (failedUntil.get(row.key) ?? 0) > Date.now();
    const behind = !passed && readAt.get(row.key) !== shownOf(row) && !upToDate(kept, row);
    return { kept, behind };
  }

  async function roomForOne(): Promise<void> {
    for (let rest = pace.rest(1); rest; rest = pace.rest(1)) await pause(rest);
  }

  async function readOne(row: SidebarConversation, kept: ShownTask | undefined): Promise<void> {
    const { key: threadId, job } = row;
    readAt.set(threadId, shownOf(row));
    unchanged.add(threadId);
    const task = await readTask(job.id, kept, roomForOne, signal).catch((cause: unknown) => {
      signal.throwIfAborted();
      if (cause instanceof APIError && cause.statusCode === 429) pace.refused();
      if (!isMissing(cause) && !isForbidden(cause)) {
        readAt.delete(threadId);
        failedUntil.set(threadId, Date.now() + AHEAD_RETRY_MS);
        throw cause;
      }
      shownTasks.forget(job.id);
      return null;
    });
    if (!task) return;
    if (unchanged.has(threadId) && shownTasks.get(job.id) === kept) {
      shownTasks.keepAhead(task);
      return;
    }
    // The reader changed it meanwhile, or left its page, whose copy may be all there is to read.
    readAt.delete(threadId);
    waiting.push(row);
  }

  async function pause(ms: number): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve, ms));
    signal.throwIfAborted();
  }

  async function work(): Promise<void> {
    working += 1;
    try {
      while (waiting.length) {
        if (document.visibilityState === 'hidden') return;
        const [row] = waiting;
        const { kept, behind } = look(row);
        const rest = behind ? pace.rest(READS_PER_TASK) : 0;
        if (rest) {
          await pause(rest);
          // The list may have changed meanwhile, or the reader opened the task.
          continue;
        }
        waiting.shift();
        if (!behind) continue;
        const done = pace.begin();
        try {
          await readOne(row, kept);
          await pause(AHEAD_PAUSE_MS);
        } finally {
          done();
        }
      }
    } catch {
      // Stopped, or the server is out of reach or busy. The list asks again when it changes next.
      waiting = [];
    } finally {
      working -= 1;
    }
  }

  return {
    want: (rows, openKey) => {
      if (signal.aborted) return;
      waiting = nextTasks(rows, openKey);
      for (let line = working; line < AT_ONCE; line += 1) void work();
    },
    stop: () => {
      waiting = [];
      unsubscribe();
      pace.stop();
      controller.abort();
    },
  };
}
