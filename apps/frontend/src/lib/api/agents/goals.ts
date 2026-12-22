import { jsonRequest, requestJson, requestOk } from '../request';

export interface GoalApi {
  objective: string;
  state: 'active' | 'paused' | 'complete';
  revision: number;
  /** The owner's own bound; null when they stated none. */
  max_rounds: number | null;
  rounds_used: number;
  pause_reason: GoalPauseReason | null;
  pause_detail: string | null;
  completion_basis: 'model_reported' | null;
}

export type GoalPauseReason =
  | 'user'
  | 'fork'
  | 'needs_input'
  | 'round_limit'
  | 'execution_failed'
  | 'cancelled'
  | 'report_invalid'
  | 'report_unavailable'
  | 'runtime_unsupported'
  | 'context_lost'
  | 'access_denied'
  | 'quota_unavailable'
  | 'scheduling_failed'
  | 'archived';

export type GoalReportParse = 'absent' | 'valid' | 'invalid' | 'unavailable';

export type GoalReportOutcome = 'complete' | 'needs_input';

export interface GoalInputApi {
  objective: string;
  max_rounds?: number;
}

export interface GoalLimitsApi {
  max_objective_chars: number;
}

export interface GoalWriteApi {
  goal: GoalInputApi;
  revision?: number;
}

export interface GoalResponseApi {
  revision: number;
}

const goalPath = (threadId: string, suffix = '') =>
  `/v1/agent/threads/${encodeURIComponent(threadId)}/goal${suffix}`;

export async function getAgentGoal(threadId: string): Promise<GoalResponseApi> {
  return requestJson(goalPath(threadId));
}

export async function setAgentGoal(threadId: string, body: GoalWriteApi): Promise<GoalResponseApi> {
  return requestJson(goalPath(threadId), jsonRequest('PUT', body));
}

export async function pauseAgentGoal(threadId: string): Promise<GoalResponseApi> {
  return requestJson(goalPath(threadId, '/pause'), {
    method: 'POST',
  });
}

export async function resumeAgentGoal(threadId: string): Promise<GoalResponseApi> {
  return requestJson(goalPath(threadId, '/resume'), {
    method: 'POST',
  });
}

/** `revision` is the goal the owner confirmed removing: one edited or replaced since is refused. */
export async function clearAgentGoal(threadId: string, revision: number): Promise<void> {
  return requestOk(goalPath(threadId), jsonRequest('DELETE', { revision }));
}
