// Which of the owner's tasks run, and which ended, as this tab already knows it: from the change
// stream, and from the tasks the page keeps for a quick return (`shownTasks`, which the task list
// fills ahead). It asks the server nothing, and starts to listen with the first who asks it.
//
// A kept copy can be old: the task it shows running may have ended long before anyone looked
// here. So the first sight of a task only sets its state, and an end is told of a task that was
// seen to run since: by the change stream, or by a later read of it.
import { useSyncExternalStore } from 'react';
import { onAgentRecordsChanged, type AgentRecordsChange } from '../../pushedRecords';

export interface OwnTask {
  threadId: string;
  /** Its newest turn. */
  jobId: string;
  title?: string;
  /** `active`: queued or running. `stopped`: ended by its owner, or in a way nobody has to see. */
  state: 'active' | 'done' | 'failed' | 'stopped';
}

/** A task as the page keeps it. */
export interface KeptTask {
  /** What the server last answered for it: another object after each read of the task. */
  thread?: object;
  job: {
    id: string;
    thread_id: string;
    title?: string | null;
    state: string;
    conversation_state?: string | null;
    archived_at?: string | null;
  };
}

const ACTIVE = new Set(['queued', 'running']);

/** A turn's state and its conversation's, as the server names them. */
export function ownTaskState(state: string, conversation?: string | null): OwnTask['state'] {
  if (ACTIVE.has(state) || ACTIVE.has(conversation ?? '')) return 'active';
  if (state === 'failed') return 'failed';
  return state === 'cancelled' ? 'stopped' : 'done';
}

let owner: string | undefined;
let pushes: (() => void) | null = null;
let running = 0;
/**
 * What is known of a task. `sure`: it was seen to run while this was listening, and not only in
 * the one copy (`copy`) that first showed it.
 */
interface Known extends OwnTask {
  sure: boolean;
  copy?: object;
}
const tasks = new Map<string, Known>();
/** The turns the change stream has told of: its word is newer than a kept copy's. */
const pushedJobs = new Set<string>();
const endListeners = new Set<(task: OwnTask) => void>();
const countListeners = new Set<() => void>();

function counted(): void {
  let now = 0;
  for (const task of tasks.values()) if (task.state === 'active') now += 1;
  if (now === running) return;
  running = now;
  for (const listener of [...countListeners]) listener();
}

/** Takes in what the change stream said of a task, or what a kept `copy` of it shows. */
function note(next: OwnTask, copy?: object): void {
  const before = tasks.get(next.threadId);
  const ran = before?.state === 'active';
  // The stream tells of a change as it happens. A copy shows a task as it was when it was read.
  const seenNow = copy === undefined;
  const task: OwnTask = { ...next, title: next.title || before?.title };
  const sure =
    task.state === 'active' && (seenNow || (ran && (before.sure || copy !== before.copy)));
  tasks.set(task.threadId, { ...task, sure, copy: copy ?? before?.copy });
  if (ran && task.state !== 'active' && (before.sure || seenNow))
    for (const listener of [...endListeners]) listener(task);
}

function pushed(change: AgentRecordsChange): void {
  // Changes may have been missed, so a kept copy read since is as good as what was pushed before.
  if (change.resync) pushedJobs.clear();
  for (const thread of change.threads) {
    const task = tasks.get(thread.id);
    // One put away is not waited for.
    if (thread.deleted || thread.deleted_at || thread.archived_at) tasks.delete(thread.id);
    else if (task && thread.title) task.title = thread.title;
  }
  for (const job of change.jobs) {
    if (job.deleted) {
      for (const task of tasks.values()) if (task.jobId === job.id) tasks.delete(task.threadId);
    } else if (job.thread_id && job.state) {
      pushedJobs.add(job.id);
      note({
        threadId: job.thread_id,
        jobId: job.id,
        state: ownTaskState(job.state, job.conversation_state),
      });
    }
  }
  counted();
}

/**
 * The tasks the page keeps for `account`, as they are now. A kept copy can be older than what the
 * change stream said of the same turn, and then gives only its title.
 */
export function noteKeptTasks(account: string | undefined, kept: readonly KeptTask[]): void {
  if (account !== undefined && account !== owner) {
    // What the change stream said before anyone was named is this account's too.
    if (owner !== undefined) {
      tasks.clear();
      pushedJobs.clear();
    }
    owner = account;
  }
  for (const { job, thread } of kept) {
    const known = tasks.get(job.thread_id);
    if (job.archived_at) tasks.delete(job.thread_id);
    else if (known && pushedJobs.has(known.jobId)) known.title ||= job.title ?? undefined;
    else {
      note(
        {
          threadId: job.thread_id,
          jobId: job.id,
          title: job.title ?? undefined,
          state: ownTaskState(job.state, job.conversation_state),
        },
        thread ?? job,
      );
    }
  }
  counted();
}

function listen(): void {
  pushes ??= onAgentRecordsChanged(pushed);
}

/** Told of each task that ends, from then on. */
export function onOwnTaskEnded(listener: (task: OwnTask) => void): () => void {
  listen();
  endListeners.add(listener);
  return () => endListeners.delete(listener);
}

function onCount(listener: () => void): () => void {
  listen();
  countListeners.add(listener);
  return () => countListeners.delete(listener);
}

/** How many of the owner's tasks are queued or running. */
export function useRunningTasks(): number {
  return useSyncExternalStore(
    onCount,
    () => running,
    () => 0,
  );
}

/** For a test: as if no task had been seen. */
export function forgetOwnTasks(): void {
  pushes?.();
  pushes = null;
  owner = undefined;
  tasks.clear();
  pushedJobs.clear();
  running = 0;
}
