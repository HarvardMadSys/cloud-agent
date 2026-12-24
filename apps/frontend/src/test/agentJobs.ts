import type {
  AgentAttemptSummaryApi,
  AgentAttemptTelemetryApi,
  AgentJobApi,
  AgentThreadApi,
  GoalApi,
} from '@/lib/api/agents';
import type { ApiSchemas } from '@/lib/api/generated';

export function jobRow(fields: Partial<AgentJobApi>): AgentJobApi {
  return { attempt_telemetry: [], ...fields } as AgentJobApi;
}

/** What a thread read carries besides its jobs and messages: here, a temporary chat's. */
export function threadFields(
  threadId: string,
): Pick<AgentThreadApi, 'thread_id' | 'title' | 'repo'> {
  return { thread_id: threadId, title: 'Conversation', repo: null };
}

// Most turn rows the tests build start here. Typed against the published schema, a field the API
// stops sending, or a required one it adds, fails the type check here.
const running = {
  id: 'ajob_1',
  thread_id: 'athr_1',
  parent_job_id: null,
  repo: 'o/n',
  task_prompt: 'fix the flaky test\nmore detail',
  runtime: 'claude-code',
  model: 'glm-5.1',
  base_sha: 'abcdef1234567890',
  output_branch: 'agent/athr_1',
  state: 'running' as const,
  conversation_state: 'running',
  cancel_requested: false,
  current_attempt_id: 1,
  attempt_telemetry: [],
  published_pr_url: null,
  detail: null,
  created_at: null,
  updated_at: null,
  turn_no: 1,
  revision: 1,
  thread_revision: 1,
} satisfies ApiSchemas['AgentJobResponse'];

export const RUNNING_JOB = jobRow(running);

/** A conversation's goal, active and in its first round unless `fields` say otherwise. */
export function goalView(fields: Partial<GoalApi> = {}): GoalApi {
  return {
    goal_id: 'agoal_1',
    objective: 'make the tests pass',
    state: 'active',
    revision: 1,
    max_rounds: null,
    rounds_used: 0,
    pause_reason: null,
    pause_detail: null,
    completion_basis: null,
    completed_by_job_id: null,
    created_at: null,
    updated_at: null,
    ...fields,
  };
}

/** An attempt as a turn row lists it, with nothing known about its context or timing. */
export function attemptSummary(
  attemptId = 1,
  fields: Partial<AgentAttemptSummaryApi> = {},
): AgentAttemptSummaryApi {
  return {
    attempt_id: attemptId,
    attempt_no: 1,
    continuity_mode: null,
    context_status: null,
    started_at: null,
    duration_ms: null,
    ...fields,
  };
}

/** An attempt's telemetry read before anything was measured. */
export function attemptTelemetry(attemptId = 1): AgentAttemptTelemetryApi {
  return { ...attemptSummary(attemptId), resources: null };
}
