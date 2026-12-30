// Reads the conversations the reader is likely to open next before they are opened, so that a first
// click on one shows it at once, as going back to one does. The task list loads this file when the
// browser is idle (`sidebar/useTasksAhead.ts`), so the first page does not wait for it.

import {
  getAgentJob,
  getAgentJobThread,
  readTrajectory,
  type AgentJobApi,
  type AgentThreadApi,
} from '@/lib/api/agents';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import type { AgentReadScope } from '@/lib/api/agentReadScope';
import type { ShownTask, ShownTasks } from '@/lib/api/shownTasks';
import { readThrough } from '@/lib/api/agents/trajectoryPlaces';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { APIError } from '@/lib/utils/errors';
import { isActiveJobState } from '@/components/features/agents/conversationJob';
import { createThreadHistoryReader } from '@/components/features/agents/reading/threadHistory';
import { isForbidden, isMissing } from '@/components/features/agents/readFailures';
import { createReadsPace, READS_PER_TASK } from './readsPace';
import type { SidebarConversation } from './useConversationList';

/** How many of the conversations with the newest activity are read ahead. */
export const TASKS_AHEAD_MAX = 12;
/** A conversation with more pages of steps, of 1,000 or about 4 MB each, is left to its page. */
export const STEP_PAGES_MAX = 4;
/** How many are read at a time, so that the page's own reads find a free connection. */
const AT_ONCE = 2;
/** The pause after each. */
export const AHEAD_PAUSE_MS = 100;
/** How long one whose read failed is passed over, so that it does not hold up the others. */
export const AHEAD_RETRY_MS = 30_000;

/**
 * By conversation, the attempt after which one had too many pages of steps. A read from there or
 * from before would be dropped too; one from further on, where the copy that its page left ends,
 * may not be. A deleted turn can make a conversation short enough again: it is then left to its
 * page until the app is loaded anew.
 */
type TooLong = Map<string, number>;
/** By the owner whose tasks are kept, so that opening the list again does not forget it. */
const tooLongOf = new WeakMap<ShownTasks, TooLong>();

/** The newest turn's row, once it is known which turn that is. */
function newestRow(job: AgentJobApi, thread: AgentThreadApi): AgentJobApi {
  const newest = thread.current_job_id;
  return (newest && newest !== job.id && thread.jobs.find((row) => row.id === newest)) || job;
}

/**
 * The conversation at its newest turn, as its page would have it when the reader leaves. Of one
 * that is `kept`, only what was added since is read. Null when there is nothing to keep; one with
 * too many steps is then in `tooLong`.
 */
async function readTask(
  jobId: string,
  kept: ShownTask | undefined,
  tooLong: TooLong,
  room: () => Promise<void>,
  signal: AbortSignal,
): Promise<ShownTask | null> {
  const row = getAgentJob(jobId);
  // Not the scope's reads, which may be held for a page that is opening.
  const history = createThreadHistoryReader(
    { getAgentJob: (id) => (id === jobId ? row : getAgentJob(id)), getAgentJobThread },
    kept && { jobId: kept.job.id, thread: kept.thread },
  );
  // The rows first: a turn's log is whole before its row says that the turn is over.
  const [asked, thread] = await Promise.all([row, history.read(jobId)]);
  signal.throwIfAborted();
  if (!thread) return null;
  const job = newestRow(asked, thread);
  const held = kept?.thread.thread_id === thread.thread_id ? kept : undefined;
  const before = held?.trajectory ?? NO_TRAJECTORY;
  const after = readThrough(before);
  const added = await readTrajectory(job.id, {
    after,
    signal,
    pages: STEP_PAGES_MAX,
    room,
  });
  if (!added) {
    tooLong.set(thread.thread_id, after);
    return null;
  }
  const same = held?.job.id === job.id && held.job.state === job.state;
  return {
    job,
    thread,
    trajectory: withRead(before, added),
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
  const tooLong: TooLong = tooLongOf.get(shownTasks) ?? new Map();
  tooLongOf.set(shownTasks, tooLong);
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

  /** Whether a read that goes on from `kept` would again find too many steps. */
  function isTooLong(threadId: string, kept: ShownTask | undefined): boolean {
    const after = tooLong.get(threadId);
    return after !== undefined && after >= readThrough(kept?.trajectory ?? NO_TRAJECTORY);
  }

  /** The copy a read of the row's conversation goes on from, and whether there is one to make. */
  function look(row: SidebarConversation): { kept: ShownTask | undefined; behind: boolean } {
    shownTasks.addTurn(row.key, row.job.id);
    const kept = shownTasks.get(row.job.id);
    const passed = (failedUntil.get(row.key) ?? 0) > Date.now();
    const behind =
      !passed &&
      readAt.get(row.key) !== shownOf(row) &&
      !upToDate(kept, row) &&
      !isTooLong(row.key, kept);
    return { kept, behind };
  }

  async function roomForOne(): Promise<void> {
    for (let rest = pace.rest(1); rest; rest = pace.rest(1)) await pause(rest);
  }

  async function readOne(row: SidebarConversation, kept: ShownTask | undefined): Promise<void> {
    const { key: threadId, job } = row;
    readAt.set(threadId, shownOf(row));
    unchanged.add(threadId);
    const task = await readTask(job.id, kept, tooLong, roomForOne, signal).catch(
      (cause: unknown) => {
        signal.throwIfAborted();
        if (cause instanceof APIError && cause.statusCode === 429) pace.refused();
        if (!isMissing(cause) && !isForbidden(cause)) {
          readAt.delete(threadId);
          failedUntil.set(threadId, Date.now() + AHEAD_RETRY_MS);
          throw cause;
        }
        shownTasks.forget(job.id);
        return null;
      },
    );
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
