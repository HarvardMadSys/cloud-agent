import type {
  AgentAttemptSummaryApi,
  AgentAttemptTelemetryApi,
  AgentJobApi,
  AgentThreadApi,
  GoalApi,
  GoalResponseApi,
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

// Most turn rows the tests build start here. Typed against the published schema as well, a field
// the API stops sending, or a required one it adds, fails the type check here.
const running: AgentJobApi & ApiSchemas['AgentJobResponse'] = {
  id: 'ajob_1',
  thread_id: 'athr_1',
  parent_job_id: null,
  repo: 'o/n',
  task_prompt: 'fix the flaky test\nmore detail',
  runtime: 'claude-code',
  model: 'glm-5.1',
  base_sha: 'abcdef1234567890',
  output_branch: 'agent/athr_1',
  state: 'running',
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
};

export const RUNNING_JOB: AgentJobApi = running;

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

/** An active conversation goal, one round in. */
export function goalView(fields: Partial<GoalApi> = {}): GoalApi {
  return {
    goal_id: 'agoal_1',
    objective: 'make the tests pass',
    state: 'active',
    revision: 2,
    max_rounds: 10,
    rounds_used: 1,
    pause_reason: null,
    pause_detail: null,
    completion_basis: null,
    completed_by_job_id: null,
    created_at: null,
    updated_at: null,
    ...fields,
  };
}

/** A goal write's answer; the tests read only its revision. */
export function goalResponse(revision: number): GoalResponseApi {
  return { thread_id: 'athr_1', revision, goal: null };
}
