import type { ApiSchemas } from '../generated';
import type { Sent } from '../sent';
import { requestJson, withQuery } from '../request';

export type AgentNotificationJobApi = Sent<ApiSchemas['AgentNotificationJob']>;

export type AgentNotificationThreadApi = Sent<ApiSchemas['AgentNotificationThread']>;

export type AgentNotificationStateApi = Sent<ApiSchemas['AgentNotificationStateResponse']>;

export async function getAgentNotificationState(
  cursor?: string,
): Promise<AgentNotificationStateApi> {
  return requestJson(withQuery('/v1/agent/notifications/state', { limit: 200, cursor }));
}
