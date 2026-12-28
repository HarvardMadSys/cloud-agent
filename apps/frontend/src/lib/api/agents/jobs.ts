import { fetchWithAuth, jsonOrThrow } from '../client';
import type { ApiSchemas } from '../generated';
import { jsonRequest, requestJson } from '../request';
import type { Sent } from '../sent';
import { submitOnce } from './idempotency';
import { worded } from '@/lib/utils/errors';

export type AgentJobApiState = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled';

/** Why a turn cannot be forked now: the first reason that applies. */
export type NativeForkBlockerApi = NonNullable<
  ApiSchemas['AgentJobResponse']['native_fork_unavailable']
>;

/**
 * The schema types `state` and `title_source` as plain strings; the server sends only these values.
 * A history page's preview row (`thread_preview`) empties its wide fields but still sends them.
 */
export type AgentJobApi = Omit<Sent<ApiSchemas['AgentJobResponse']>, 'state' | 'title_source'> & {
  state: AgentJobApiState;
  title_source: 'fallback' | 'generated' | 'manual' | 'inherited' | null;
};

type McpPolicyApi = 'deny' | 'confirm' | 'allow';

/**
 * A capability the map does not name is denied, so an empty map switches the server off unless
 * `use_defaults` is set. The schema types each policy as a plain string; the server accepts only
 * these three.
 */
export type McpBindingInputApi = Omit<
  ApiSchemas['McpBindingInput'],
  'tools' | 'resources' | 'prompts'
> & {
  tools?: Record<string, McpPolicyApi>;
  resources?: Record<string, McpPolicyApi>;
  prompts?: Record<string, McpPolicyApi>;
};

/** A native `name@marketplace` (Claude, Codex) or an npm package (pi, OpenCode, Kilo). */
export type AgentPluginInputApi = ApiSchemas['SandboxPlugin'];

export type CreateAgentJobRequest = ApiSchemas['AgentJobCreate'];

/** For `worded`. Here, because a new task loads this file first and `goals.ts` later. */
export const GOAL_REFUSALS = { goal_unsupported: 'goal.agentUnsupported' } as const;

export async function getAgentJob(jobId: string): Promise<AgentJobApi> {
  return requestJson(`/v1/agent/jobs/${encodeURIComponent(jobId)}?include_resources=false`);
}

/**
 * `account` scopes the pending key: another account signed in to this tab must neither reuse nor
 * retire it.
 */
export async function createAgentJob(
  body: CreateAgentJobRequest,
  options: { account?: string } = {},
): Promise<AgentJobApi> {
  const request = { ...body, task_prompt: body.task_prompt.trim() };
  const key = `agent-submission-request-create${options.account ? `:${options.account}` : ''}`;
  return submitOnce<AgentJobApi>(key, (requestId) =>
    fetchWithAuth('/v1/agent/jobs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Idempotency-Key': requestId },
      body: JSON.stringify(request),
    }),
  ).catch(worded(GOAL_REFUSALS));
}

/** A turn that ended before the request came is answered as it ended, `cancel_requested` false. */
export async function cancelAgentJob(jobId: string): Promise<ApiSchemas['AgentJobCancelResponse']> {
  return requestJson(`/v1/agent/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' });
}

export type AgentForkApi = AgentJobApi & Pick<ApiSchemas['AgentForkResponse'], 'fork_files'>;

/**
 * Fork the settled turn `jobId` into a second live session, without a prompt. Returns the copied
 * anchor turn.
 *
 * With `requestId` the caller owns the key. Otherwise only `native_fork_failed`, a failure recorded
 * for good, retires it, so that the next click starts a new fork.
 */
export async function forkAgentJob(
  jobId: string,
  options: {
    requestId?: string;
    /** Left out of the task lists, and archived or deleted with its conversation. */
    sideChat?: boolean;
    /** An Edit & rewind: the copy is titled as one, apart from a Fork of the same turn. */
    rewind?: boolean;
    /** A copy of the files, or the same ones, which a side chat always gets. */
    workspace?: 'own' | 'shared';
  } = {},
): Promise<AgentForkApi> {
  const own = options.workspace === 'own';
  const body = {
    ...(options.sideChat ? { side_chat: true } : {}),
    ...(options.rewind ? { rewind: true } : {}),
    ...(own ? { workspace: 'own' } : {}),
  };
  const hasBody = Object.keys(body).length > 0;
  // A copy can take minutes, and an edge proxy gives up a request without an answer long before.
  const ask = await import('../progressAnswer').then(
    ({ fetchWithProgress }) =>
      (path: string, init: RequestInit) =>
        fetchWithProgress(path, init, () => undefined),
    () => fetchWithAuth,
  );
  const send = (requestId: string) =>
    ask(`/v1/agent/jobs/${encodeURIComponent(jobId)}/fork`, {
      ...(hasBody ? jsonRequest('POST', body) : { method: 'POST' }),
      headers: {
        'Idempotency-Key': requestId,
        ...(hasBody ? { 'Content-Type': 'application/json' } : {}),
      },
    });
  if (options.requestId) return jsonOrThrow(await send(options.requestId));
  // Each kind keeps its own key, so the lost response of one is not replayed as another.
  const kind = `${options.rewind ? '-rewind' : ''}${own ? '-own' : ''}`;
  const key = `agent-native-fork-request-${jobId}${kind}`;
  return submitOnce(key, send, { retires: 'native_fork_failed' });
}
