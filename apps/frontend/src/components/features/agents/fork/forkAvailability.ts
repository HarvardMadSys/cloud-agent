import type { NativeForkBlockerApi } from '@/lib/api/agents';
import type { TranslationKey } from '@/lib/i18n/translate';
import { isActiveJobState, isSuccessfulState } from '../conversationJob';
import '@/lib/i18n/dictionaries/forkBlocked';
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
 * Why the task menu's Fork cannot fork the shown turn, or null when it can. What the page knows
 * comes before the server's reason (`native_fork_unavailable`).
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

/** The server's reasons that end by themselves; each holds for every turn at once. */
const PASSING: ReadonlySet<NativeForkBlockerApi> = new Set(['running', 'forking']);

interface ForkAnchor {
  state?: AgentJobState;
  forkable: boolean;
  forkUnavailable?: NativeForkBlockerApi | null;
}

/**
 * Whether a message offers a fork at `anchor`: it can fork now, or only a passing reason stands in
 * the way. The server names a run in the workspace before anything else, so the turn's own state
 * is checked here.
 */
export function offersFork(anchor: ForkAnchor): boolean {
  if (anchor.forkable) return true;
  const code = anchor.forkUnavailable;
  return Boolean(code && PASSING.has(code) && isSuccessfulState(anchor.state));
}

/**
 * Why the page's message controls cannot fork now, or null when they can; each reason holds for
 * every message at once.
 */
export function messageForkBlocked(job: ForkJob): TranslationKey | null {
  if (job.archivedAt) return 'fork.blocked.archived';
  if (isActiveJobState(job.state)) return 'fork.blocked.running';
  const code = job.nativeForkUnavailable;
  if (code && PASSING.has(code)) return `fork.blocked.${code}`;
  return null;
}

export function hasForkWorkspace(job: ForkJob): boolean {
  return Boolean(job.sandboxId && job.workspaceShared);
}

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
