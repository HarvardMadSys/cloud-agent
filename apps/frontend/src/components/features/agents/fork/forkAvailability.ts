// Why a Fork control cannot be used, in the owner's words. A control that
// cannot do anything stays on screen marked unavailable, and its tooltip
// gives one of these reasons.

import type { NativeForkBlockerApi } from '@/lib/api/agents';
import type { TranslationKey } from '@/lib/i18n/translate';
import { isActiveJobState, isSuccessfulState } from '../conversationJob';
import type { AgentJob, AgentJobState } from '../types';

type ForkJob = Pick<
  AgentJob,
  | 'state'
  | 'archivedAt'
  | 'sandboxId'
  | 'workspaceShared'
  | 'nativeState'
  | 'nativeForkAvailable'
  | 'nativeForkUnavailable'
>;

/**
 * Why the task menu's Fork cannot fork the shown turn, or null when it can.
 *
 * What the page knows comes first: a fork it is creating, an archived task, a
 * run still going. Then the server's reason (`native_fork_unavailable`), which
 * runs the same checks as the fork itself.
 */
export function forkBlockedReason(job: ForkJob, forking: boolean): TranslationKey | null {
  if (forking) return 'fork.wait';
  if (job.archivedAt) return 'fork.blocked.archived';
  if (isActiveJobState(job.state)) return 'fork.blocked.running';
  if (!hasForkWorkspace(job)) return 'fork.blocked.workspace';
  if (job.nativeForkAvailable) return null;
  if (job.nativeForkUnavailable) return `fork.blocked.${job.nativeForkUnavailable}`;
  if (job.nativeState === 'fork_preparing') return 'fork.blocked.forking';
  return 'fork.blocked.unknown';
}

/**
 * The server's reasons that end by themselves: a run, or a Fork, still going
 * in the conversation's workspace. They hold for every turn of it at once.
 */
const PASSING: ReadonlySet<NativeForkBlockerApi> = new Set(['running', 'forking']);

/** A turn as a Fork from here or Edit & rewind would fork it. */
interface ForkAnchor {
  state?: AgentJobState;
  forkable: boolean;
  forkUnavailable?: NativeForkBlockerApi | null;
}

/**
 * Whether a message offers Fork from here, or Edit & rewind, at `anchor`: the
 * turn can be forked, or it succeeded and only a reason that passes stands in
 * the way. The server names a run in the workspace before anything else, so
 * the turn's own state is checked here. A turn the server cannot fork for a
 * lasting reason (it did not succeed, its agent, subscription or host cannot
 * fork, its session is not ready) offers none; the task menu's Fork says why
 * for the turn on screen.
 */
export function offersFork(anchor: ForkAnchor): boolean {
  if (anchor.forkable) return true;
  const code = anchor.forkUnavailable;
  return Boolean(code && PASSING.has(code) && isSuccessfulState(anchor.state));
}

/**
 * Why the Fork from here and Edit & rewind controls on the page cannot fork
 * now, or null when they can. Each reason holds for every message at once: the
 * task is archived, its run is still going, or the server reports a run or a
 * Fork in the workspace (`native_fork_unavailable`). A task with no workspace
 * offers neither control, so it has no reason here.
 */
export function messageForkBlocked(job: ForkJob): TranslationKey | null {
  if (job.archivedAt) return 'fork.blocked.archived';
  if (isActiveJobState(job.state)) return 'fork.blocked.running';
  const code = job.nativeForkUnavailable;
  if (code && PASSING.has(code)) return `fork.blocked.${code}`;
  return null;
}

/**
 * Whether the task has a workspace a fork can share. Without one, no message
 * offers Fork from here or Edit & rewind.
 */
export function hasForkWorkspace(job: ForkJob): boolean {
  return Boolean(job.sandboxId && job.workspaceShared);
}

/** Whether the shown turn's reply offers Fork from here (`offersFork`). */
export function offersCurrentFork(job: ForkJob): boolean {
  return (
    hasForkWorkspace(job) &&
    offersFork({
      state: job.state,
      forkable: Boolean(job.nativeForkAvailable),
      forkUnavailable: job.nativeForkUnavailable,
    })
  );
}
