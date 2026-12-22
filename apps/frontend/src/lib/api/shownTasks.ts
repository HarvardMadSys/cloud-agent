import type {
  AgentGitWorkspaceMetadataApi,
  AgentJobApi,
  AgentThreadApi,
  AgentThreadEventApi,
} from './agents';

/** A task as its page had it when the reader left: whole as of a read, and what streamed since. */
export interface ShownTask {
  job: AgentJobApi;
  thread: AgentThreadApi;
  events: AgentThreadEventApi[];
  /** Where the next read of its events resumes (`resumeAfter`). */
  after: number;
  /** Whether `events` has every event of the turn. */
  ended: boolean;
  /** The whole prompts of its turns, by job id: `thread` has previews of long ones. */
  prompts: ReadonlyMap<string, string>;
  /** The changes its workspace had, if they had been read. */
  gitMetadata?: AgentGitWorkspaceMetadataApi;
}

/** What happened to a conversation, as this tab's own calls and the change stream tell it. */
export interface ShownTaskChange {
  deleted?: boolean;
  archived?: boolean;
  title?: string;
}

export interface ShownTasks {
  /** The copy of the conversation that has the turn, which may have been left at another one. */
  get: (jobId: string) => ShownTask | undefined;
  /** `jobId` is a turn of `threadId`: it may have started since the conversation was left. */
  addTurn: (threadId: string, jobId: string) => void;
  keep: (task: ShownTask) => void;
  /** The turns last shown, newest first. */
  recent: (limit: number) => string[];
  /** The conversation changed: a deleted one is not kept again. */
  changed: (threadId: string, change: ShownTaskChange) => void;
  /** The turn was deleted. */
  deletedJob: (jobId: string) => void;
  /** The server no longer answers for the turn. */
  forget: (jobId: string) => void;
  clear: () => void;
}

export const SHOWN_TASKS_MAX = 8;
/** What the kept tasks may hold together, in characters of their JSON values. */
export const SHOWN_TASKS_MAX_SIZE = 24_000_000;

/** Visits each value but not its text: a log of 20,000 events takes a few milliseconds. */
function sizeOf(value: unknown): number {
  if (typeof value === 'string') return value.length;
  if (typeof value !== 'object' || value === null) return 8;
  let size = 32;
  for (const key in value) size += sizeOf((value as Record<string, unknown>)[key]);
  return size;
}

interface Kept {
  task: ShownTask;
  size: number;
  /** Every turn known to be the conversation's, by job id. */
  turns: Set<string>;
}

/**
 * The tasks the reader left last, so that going back to one shows it at once. The page reads the
 * task again behind it, so an entry may be behind the server; it is dropped when its task may no
 * longer be read (`AgentReadProvider`, `useAgentJob`). One owner's: it lives in their read scope.
 */
export function createShownTasks(): ShownTasks {
  /** By conversation, the one shown last at the end. */
  const kept = new Map<string, Kept>();
  /** Turns and conversations: a page can still be showing one that was deleted, and leave later. */
  const deleted = new Set<string>();
  /** What was last said of whether a conversation is archived, until its page is next left. */
  const archived = new Map<string, boolean>();

  function fit(): void {
    let total = 0;
    for (const { size } of kept.values()) total += size;
    for (const [threadId, { size }] of kept) {
      if (kept.size <= SHOWN_TASKS_MAX && total <= SHOWN_TASKS_MAX_SIZE) return;
      kept.delete(threadId);
      total -= size;
    }
  }

  function forget(jobId: string): void {
    for (const [threadId, { turns }] of kept) if (turns.has(jobId)) kept.delete(threadId);
  }

  return {
    get: (jobId) => [...kept.values()].find(({ turns }) => turns.has(jobId))?.task,
    addTurn: (threadId, jobId) => {
      kept.get(threadId)?.turns.add(jobId);
    },
    keep: (task) => {
      const { thread_id: threadId } = task.job;
      kept.delete(threadId);
      const { job, thread, events, prompts, gitMetadata } = task;
      const turns = new Set([job.id, ...thread.jobs.map((turn) => turn.id)]);
      if (deleted.has(threadId) || [...deleted].some((jobId) => turns.has(jobId))) return;
      // The page was left before it had read that the conversation was archived, or restored.
      const moved = archived.get(threadId) ?? Boolean(job.archived_at);
      archived.delete(threadId);
      if (moved !== Boolean(job.archived_at)) return;
      const size = sizeOf([job, thread, events, ...prompts, gitMetadata]);
      // One transcript too long to keep does not push out the others.
      if (size > SHOWN_TASKS_MAX_SIZE) return;
      kept.set(threadId, { task, size, turns });
      fit();
    },
    recent: (limit) =>
      [...kept.values()]
        .slice(-limit)
        .reverse()
        .map(({ task }) => task.job.id),
    changed: (threadId, change) => {
      if (change.deleted) deleted.add(threadId);
      if (change.archived !== undefined) archived.set(threadId, change.archived);
      const entry = kept.get(threadId);
      if (!entry) return;
      const { job } = entry.task;
      const moved = change.archived !== undefined && change.archived !== Boolean(job.archived_at);
      if (change.deleted || moved) kept.delete(threadId);
      else if (change.title !== undefined && change.title !== job.title)
        entry.task = { ...entry.task, job: { ...job, title: change.title } };
    },
    deletedJob: (jobId) => {
      deleted.add(jobId);
      forget(jobId);
    },
    forget,
    clear: () => kept.clear(),
  };
}
