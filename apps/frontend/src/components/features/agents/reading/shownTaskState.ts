import { useEffect, useRef, useState, type MutableRefObject } from 'react';
import type { AgentGitWorkspaceMetadataApi, AgentJobApi, AgentThreadApi } from '@/lib/api/agents';
import type { AgentReadScope } from '@/lib/api/agentReadScope';
import type { ShownTask } from '@/lib/api/shownTasks';
import type { Trajectory } from '@/lib/api/agents/spans';
import { NO_TRAJECTORY } from '@/lib/trajectory/trajectory';
import { overlayPushed } from '@/components/features/agents/pushedRecords';
import { isActiveJobState } from '@/components/features/agents/conversationJob';
import { isForbidden, isMissing } from '@/components/features/agents/readFailures';
import type { TurnGitRead } from './useTurnGitMetadata';

/**
 * What stands behind the task on screen: only the copy kept when it was left, this page's own
 * read, or a refusal since, after which it is not kept again.
 */
type Standing = 'kept' | 'read' | 'refused';

interface LoadedTask {
  jobId: string;
  reads: AgentReadScope;
}

/** The turn with which a conversation was last read in full. */
export interface LoadedTurn extends LoadedTask {
  threadId: string;
  /** All that was done in the turn is held: it was over when read, or its stream said so. */
  ended: boolean;
  /**
   * The page has begun to draw a later turn: what is held of the attempts after this one is not
   * whole.
   */
  after?: number;
}

/** What `useAgentJob` holds before its first read. */
interface TaskStart {
  api: AgentJobApi | null;
  thread: AgentThreadApi | null;
  /** The same thread as its reader starts from, with where it was read. */
  read?: { jobId: string; reads: AgentReadScope; thread: AgentThreadApi };
  trajectory: Trajectory;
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
      api: null,
      thread: null,
      trajectory: NO_TRAJECTORY,
      loaded: null,
      prompts: new Map(),
      standing: 'read',
    };
  const { job, thread, trajectory, ended, prompts, gitMetadata } = shown;
  return {
    api: overlayPushed(job),
    thread,
    read: { jobId: job.id, reads, thread },
    trajectory,
    loaded: { jobId: job.id, threadId: thread.thread_id, reads, ended },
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
  { api, thread, trajectory, loaded, prompts, gitMetadata, standing }: TaskOnScreen,
): ShownTask | null {
  if (!api || !thread || !loaded || standing === 'refused') return null;
  if (api.id !== jobId || loaded.jobId !== jobId || loaded.reads !== reads) return null;
  return {
    job: api,
    thread,
    trajectory,
    ended: loaded.ended,
    prompts,
    gitMetadata: gitMetadata ?? undefined,
  };
}

interface TaskOnScreen {
  api: AgentJobApi | null;
  thread: AgentThreadApi | null;
  trajectory: Trajectory;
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
