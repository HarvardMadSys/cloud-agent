import { isActiveConversationState, isActiveJobState } from '../conversationJob';
import type { AgentGoal, AgentJob } from '../types';

/**
 * Whether anything in this conversation is still moving: a later turn can be queued behind the
 * selected one.
 */
export function hasLiveWork(job: Pick<AgentJob, 'state' | 'conversationState'>): boolean {
  if (isActiveJobState(job.state)) return true;
  return isActiveConversationState(job.conversationState);
}

/**
 * An `active` goal is briefly idle between rounds, so the shown turn cannot say whether more is to
 * come.
 */
export function hasActiveGoal(goal: Pick<AgentGoal, 'state'> | null | undefined): boolean {
  return goal?.state === 'active';
}
