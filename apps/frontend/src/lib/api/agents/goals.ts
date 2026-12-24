import type { ApiSchemas } from '../generated';
import type { Sent } from '../sent';
import { jsonRequest, requestJson, requestOk } from '../request';

/** `max_rounds` is the owner's own bound; null when they stated none. */
export type GoalApi = Sent<ApiSchemas['GoalView']>;

export type GoalPauseReason = NonNullable<GoalApi['pause_reason']>;

export type GoalReportParse = NonNullable<ApiSchemas['AgentJobResponse']['goal_report_parse']>;

export type GoalReportOutcome = NonNullable<ApiSchemas['AgentJobResponse']['goal_report_outcome']>;

export type GoalInputApi = ApiSchemas['GoalInput'];

export type GoalLimitsApi = Sent<ApiSchemas['GoalLimits']>;

export type GoalWriteApi = ApiSchemas['GoalRequest'];

export type GoalResponseApi = Sent<ApiSchemas['GoalResponse']>;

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
