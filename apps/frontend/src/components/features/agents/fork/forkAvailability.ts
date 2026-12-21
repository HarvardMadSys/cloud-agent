// Why a Fork control cannot be used, in the owner's words. A control that
// cannot do anything stays on screen marked unavailable, and its tooltip
// gives one of these reasons.

import type { TranslationKey } from '@/lib/i18n/translate';
import { isActiveJobState } from '../conversationJob';
import type { AgentJob } from '../types';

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
  if (!job.sandboxId || !job.workspaceShared) return 'fork.blocked.workspace';
  if (job.nativeForkAvailable) return null;
  if (job.nativeForkUnavailable) return `fork.blocked.${job.nativeForkUnavailable}`;
  if (job.nativeState === 'fork_preparing') return 'fork.blocked.forking';
  return 'fork.blocked.unknown';
}
