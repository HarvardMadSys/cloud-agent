import type { ApiSchemas } from '../generated';
import { getJson, jsonRequest, requestJson, withQuery } from '../request';
import type { Sent } from '../sent';

export type AgentReadReceiptApi = ApiSchemas['AgentReadReceipt'];

/** `sync_cursor` is the next incremental poll's checkpoint, null on a save. */
export type AgentReadReceiptsResponse = Sent<ApiSchemas['AgentReadReceiptsResponse']>;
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
