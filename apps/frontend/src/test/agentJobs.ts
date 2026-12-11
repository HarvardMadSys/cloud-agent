import type { AgentJobApi } from '@/lib/api/agents';

/**
 * A job row for a test that names only the fields it reads. The control plane
 * always sends a job's attempt summaries; they are empty unless the test sets
 * them.
 */
export function jobRow(fields: Partial<AgentJobApi>): AgentJobApi {
  return { attempt_telemetry: [], ...fields } as AgentJobApi;
}

/** A running first turn, the job the display adapter tests project. */
export const RUNNING_JOB: AgentJobApi = {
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
  metadata: null,
  created_at: null,
  updated_at: null,
  turn_no: 1,
  revision: 1,
  thread_revision: 1,
};
