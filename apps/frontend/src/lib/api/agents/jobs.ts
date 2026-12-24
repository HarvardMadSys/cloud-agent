import { fetchWithAuth, jsonOrThrow } from '../client';
import { jsonRequest, requestJson } from '../request';
import type { ApiSchemas } from '../generated';
import type { SelectedSkillApi } from '../skills';
import type { GoalApi, GoalInputApi, GoalReportOutcome, GoalReportParse } from './goals';
import type { AgentAttemptSummaryApi, AttemptResourcesApi } from './resources';
import { submitOnce } from './idempotency';

export type AgentJobApiState = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled';

interface AgentJobAttachmentApi {
  path: string;
  size_bytes: number;
}

/** Why a turn cannot be forked now: the first reason that applies. */
export type NativeForkBlockerApi =
  | 'running'
  | 'forking'
  | 'not_succeeded'
  | 'runtime'
  | 'subscription'
  | 'host'
  | 'session'
  | 'workspace';

export interface AgentJobApi {
  /** History pages may omit large fields; the job detail is complete. */
  thread_preview?: boolean;
  skills?: SelectedSkillApi[];
  /** `goal` turns are the platform's own rounds. */
  turn_source?: 'human' | 'goal';
  goal_round?: number | null;
  goal_report_parse?: GoalReportParse | null;
  goal_report_outcome?: GoalReportOutcome | null;
  /** A failed parse's explanation, or the reason a valid report carried. */
  goal_report_detail?: string | null;
  goal?: GoalApi | null;
  title?: string | null;
  title_source?: 'fallback' | 'generated' | 'manual' | 'inherited' | null;
  id: string;
  /** Of the attempt that `duration_ms` measures. */
  started_at?: string | null;
  finished_at?: string | null;
  /** Null for a temporary workspace. */
  repo: string | null;
  task_prompt: string;
  attachments?: AgentJobAttachmentApi[];
  runtime: string;
  model: string;
  model_connection_id?: string | null;
  /** Null is Auto. */
  reasoning_effort?: string | null;
  /** The branch asked for, before it was pinned to `base_sha`. */
  base_ref?: string | null;
  base_sha: string | null;
  output_branch: string | null;
  state: AgentJobApiState;
  /** Activity across the conversation, whichever turn is viewed. */
  conversation_state: 'queued' | 'running' | 'idle' | 'failed';
  cancel_requested: boolean;
  current_attempt_id: number | null;
  /** The pull request the agent opened during this turn. */
  published_pr_url: string | null;
  detail: string | null;
  /** Raised by one on every change to this turn's row. */
  revision: number;
  /** The same counter for the conversation's row: title, pin, archive. */
  thread_revision: number;
  created_at: string | null;
  updated_at: string | null;
  pinned_at?: string | null;
  archived_at?: string | null;
  /** The attempt whose continuity and resources are attached below. */
  telemetry_attempt_id?: number | null;
  /** Null when its attempt reported none. */
  continuity_mode?: 'hot' | 'warm_native' | null;
  context_status?: 'new' | 'live' | 'restored' | 'lost' | null;
  /** Independent of `context_status`. */
  resident_state?: 'stopped' | 'starting' | 'live' | 'restarting' | 'lost' | null;
  sandbox_id?: string | null;
  workspace_shared?: boolean;
  native_state?: 'new' | 'ready' | 'fork_preparing' | 'lost' | null;
  /** On a fork, the source conversation's turn that it continues. */
  fork_anchor_job_id?: string | null;
  native_fork_available?: boolean;
  /** Null exactly when it can be forked. */
  native_fork_unavailable?: NativeForkBlockerApi | null;
  /** The newest pull request of the conversation. */
  workspace_pr_url?: string | null;
  workspace_epoch?: number | null;
  duration_ms?: number | null;
  /** Null when no accounting row exists. */
  resources?: AttemptResourcesApi | null;
  /** Summaries only; resource detail loads on selection. */
  attempt_telemetry: AgentAttemptSummaryApi[];
  thread_id: string;
  parent_job_id: string | null;
  turn_no: number;
  /** On a turn a fork copied, the original turn. */
  forked_from_job_id?: string | null;
}

/**
 * A capability the map does not name is denied, so an empty map switches the server off unless
 * `use_defaults` is set.
 */
export interface McpBindingInputApi {
  connection_id: number;
  alias?: string;
  enabled?: boolean;
  tools?: Record<string, 'deny' | 'confirm' | 'allow'>;
  resources?: Record<string, 'deny' | 'confirm' | 'allow'>;
  prompts?: Record<string, 'deny' | 'confirm' | 'allow'>;
  /** Every tool it lists asks first; can be sent before its tools are known. */
  use_defaults?: boolean;
}

export interface AgentPluginInputApi {
  /** Native `name@marketplace` (Claude, Codex) or an npm package (pi, OpenCode, Kilo). */
  plugin: string;
  /** GitHub `owner/repo` or a credential-free HTTPS Git URL, for native plugins. */
  marketplace?: string;
}

export interface CreateAgentJobRequest {
  environment_id?: string | null;
  environment_revision?: number;
  global_revision?: number;
  plugins?: AgentPluginInputApi[];
  /** Omitted uses personal defaults; an empty list selects none. */
  skill_ids?: number[];
  attachment_ids?: number[];
  mcp_bindings?: McpBindingInputApi[];
  ssh_server_ids?: string[];
  goal?: GoalInputApi;
  /** Null starts a temporary workspace, whose work is never published. */
  repo: string | null;
  task_prompt: string;
  model: string;
  model_connection_id?: string;
  runtime?: string;
  /** Omitted is Auto. */
  reasoning_effort?: string;
  base_ref?: string;
  base_sha?: string;
}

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
  return submitOnce(key, (requestId) =>
    fetchWithAuth('/v1/agent/jobs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Idempotency-Key': requestId },
      body: JSON.stringify(request),
    }),
  );
}

/** A turn that ended before the request came is answered as it ended, `cancel_requested` false. */
export async function cancelAgentJob(jobId: string): Promise<ApiSchemas['AgentJobCancelResponse']> {
  return requestJson(`/v1/agent/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' });
}

/**
 * Fork the settled turn `jobId` into a second live session in the same sandbox and workspace,
 * without a prompt. Returns the copied anchor turn.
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
  } = {},
): Promise<AgentJobApi> {
  const body = {
    ...(options.sideChat ? { side_chat: true } : {}),
    ...(options.rewind ? { rewind: true } : {}),
  };
  const hasBody = Object.keys(body).length > 0;
  const send = (requestId: string) =>
    fetchWithAuth(`/v1/agent/jobs/${encodeURIComponent(jobId)}/fork`, {
      ...(hasBody ? jsonRequest('POST', body) : { method: 'POST' }),
      headers: {
        'Idempotency-Key': requestId,
        ...(hasBody ? { 'Content-Type': 'application/json' } : {}),
      },
    });
  if (options.requestId) return jsonOrThrow(await send(options.requestId));
  // A rewind keeps its own key, so a Fork's lost response is not replayed as the rewind.
  const key = `agent-native-fork-request-${jobId}${options.rewind ? '-rewind' : ''}`;
  return submitOnce(key, send, { retires: 'native_fork_failed' });
}
