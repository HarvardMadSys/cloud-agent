import { useEffect, useRef, useState, type MutableRefObject } from 'react';
import type {
  AgentGitWorkspaceMetadataApi,
  AgentJobApi,
  AgentThreadApi,
  AgentThreadEventApi,
} from '@/lib/api/agents';
import type { AgentReadScope } from '@/lib/api/agentReadScope';
import type { ShownTask } from '@/lib/api/shownTasks';
import { overlayPushed } from './agentPush';
import { isActiveJobState } from './conversationJob';
import type { HeldThreadLog } from './conversation/threadHistory';
import { isForbidden, isMissing } from './readFailures';
import type { LoadedTurn } from './useAgentJob';
import type { TurnGitRead } from './workspace/useTurnGitMetadata';

/**
 * What stands behind the task on screen: only the copy kept when it was left, this page's own
 * read, or a refusal since, after which it is not kept again.
 */
type Standing = 'kept' | 'read' | 'refused';

interface LoadedTask {
  jobId: string;
  reads: AgentReadScope;
}

/** What `useAgentJob` holds before its first read. */
interface TaskStart {
  /** The turn all of it is at: the one asked for, or the one the kept task was left at. */
  jobId: string;
  api: AgentJobApi | null;
  thread: AgentThreadApi | null;
  /** The same thread as its reader starts from, with where it was read. */
  read?: { jobId: string; reads: AgentReadScope; thread: AgentThreadApi };
  log?: { jobId: string; events: AgentThreadEventApi[] };
  seen: Map<number, AgentThreadEventApi>;
  heldLog: HeldThreadLog | null;
  loaded: LoadedTurn | null;
  prompts: Map<string, string>;
  git?: TurnGitRead;
  standing: Standing;
}

/**
 * With a kept task, the state in which a reload of it begins; without one, nothing. Left at an
 * earlier turn than `jobId`, it is the state in which the page goes on to the conversation's next.
 */
function startFrom(shown: ShownTask | undefined, jobId: string, reads: AgentReadScope): TaskStart {
  if (!shown)
    return {
      jobId,
      api: null,
      thread: null,
      seen: new Map(),
      heldLog: null,
      loaded: null,
      prompts: new Map(),
      standing: 'read',
    };
  const { job, thread, events, after, ended, prompts, gitMetadata } = shown;
  const own = events.filter((event) => event.job_id === job.id);
  return {
    jobId: job.id,
    api: overlayPushed(job),
    thread,
    read: { jobId: job.id, reads, thread },
    log: { jobId: job.id, events },
    seen: new Map(own.map((event) => [event.id, event])),
    heldLog: { threadId: thread.thread_id, reads, events, after },
    // The log is whole, so every turn is drawn from its events and none from its stored previews.
    loaded: { jobId: job.id, reads, cursor: own.at(-1)?.id ?? 0, ended },
    prompts: new Map(prompts),
    git: gitMetadata && {
      jobId: job.id,
      threadId: job.thread_id,
      value: gitMetadata,
      live: isActiveJobState(job.state),
    },
    standing: 'kept',
  };
}

/** Where the hook starts: with `keep`, from the task kept for `jobId` (`shownTasks`). */
export function useTaskStart(jobId: string, reads: AgentReadScope, keep: boolean): TaskStart {
  const [start] = useState(() =>
    startFrom(keep ? reads.shownTasks.get(jobId) : undefined, jobId, reads),
  );
  return start;
}

/**
 * Whether a failed read takes the task off the screen. A task that is gone does. One this account
 * may no longer read does if the page only has the kept copy, which no read has confirmed. Neither
 * is kept from here on.
 */
export function takesTaskAway(
  cause: unknown,
  { jobId, reads, standing }: LoadedTask & { standing: MutableRefObject<Standing> },
): boolean {
  const missing = isMissing(cause);
  if (!missing && !isForbidden(cause)) return false;
  reads.shownTasks.forget(jobId);
  const unconfirmed = standing.current === 'kept';
  standing.current = 'refused';
  return missing || unconfirmed;
}

/** The task on screen as it can be kept: whole, and not refused since. */
function keepable(
  { jobId, reads }: LoadedTask,
  { api, thread, events, heldLog, loaded, prompts, gitMetadata, standing }: TaskOnScreen,
): ShownTask | null {
  if (!api || !thread || !heldLog || !loaded || standing === 'refused') return null;
  const whole = api.id === jobId && loaded.jobId === jobId && loaded.reads === reads;
  if (!whole) return null;
  return {
    job: api,
    thread,
    events,
    after: heldLog.after,
    ended: loaded.ended,
    prompts,
    gitMetadata: gitMetadata ?? undefined,
  };
}

interface TaskOnScreen {
  api: AgentJobApi | null;
  thread: AgentThreadApi | null;
  events: AgentThreadEventApi[];
  heldLog: HeldThreadLog | null;
  loaded: LoadedTurn | null;
  prompts: ReadonlyMap<string, string>;
  /** `undefined` before it is read, `null` when that failed. */
  gitMetadata: AgentGitWorkspaceMetadataApi | null | undefined;
  standing: Standing;
}

/** With `keep`, keeps the task on screen in the owner's scope when the page leaves it. */
export function useKeepShownTask(keep: boolean, loaded: LoadedTask, shown: TaskOnScreen): void {
  const latest = useRef<{
    reads: AgentReadScope;
    task: ShownTask | null;
    unread: boolean;
  } | null>(null);
  useEffect(() => {
    const unread = shown.standing === 'kept';
    latest.current = keep ? { reads: loaded.reads, task: keepable(loaded, shown), unread } : null;
  });
  useEffect(
    () => () => {
      const left = latest.current;
      if (left?.task) left.reads.shownTasks.keep(left.task, { unread: left.unread });
    },
    [],
  );
}
