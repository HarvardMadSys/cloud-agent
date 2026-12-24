import type { ApiSchemas } from '../generated';
import { getJson, jsonRequest, requestJson, withQuery } from '../request';

export interface AgentReadReceiptApi {
  thread_id: string;
  job_id: string;
  turn_no: number;
  attempt_id: number | null;
}
export interface AgentReadReceiptsResponse {
  user_id: string;
  receipts: AgentReadReceiptApi[];
  next_cursor: string | null;
  sync_cursor: string | null;
}
const PATH = '/v1/agent/conversations/read-receipts';

export async function listAgentReadReceipts(
  cursor?: string,
  signal?: AbortSignal,
): Promise<AgentReadReceiptsResponse> {
  return getJson(withQuery(PATH, { cursor }), signal);
}

export async function saveAgentReadReceipts(
  receipts: ApiSchemas['AgentReadReceiptInput'][],
  signal?: AbortSignal,
): Promise<AgentReadReceiptsResponse> {
  return requestJson(PATH, jsonRequest('POST', { receipts }, signal));
}
