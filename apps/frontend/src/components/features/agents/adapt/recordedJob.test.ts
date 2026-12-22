import { describe, expect, it } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import { RUNNING_JOB } from '@/test/agentJobs';
import { toDisplayJob } from './jobAdapter';
import { recordedJob } from './recordedJob';

const SETTLED: AgentJobApi = {
  ...RUNNING_JOB,
  state: 'failed',
  conversation_state: 'failed',
  detail: 'retained sandbox activation lease expired; context marked lost',
  title: 'Fix the flaky test',
  published_pr_url: 'https://github.com/o/n/pull/44',
  workspace_pr_url: 'https://github.com/o/n/pull/45',
  attachments: [{ path: 'notes.txt', size_bytes: 12 }],
  turn_source: 'goal',
  goal_round: 2,
  model_connection_id: 'mconn_1',
  reasoning_effort: 'high',
  duration_ms: 1200,
  fork_anchor_job_id: 'ajob_0',
} as AgentJobApi;

describe('a job read without its log or its conversation', () => {
  it.each([
    ['running', RUNNING_JOB],
    ['queued', { ...RUNNING_JOB, state: 'queued', current_attempt_id: null }],
    ['settled', SETTLED],
    ['with a link that is not a web address', { ...SETTLED, published_pr_url: 'javascript:1' }],
  ] as [string, AgentJobApi][])('reads as the task page first shows it: %s', (_, job) => {
    expect(recordedJob(job)).toEqual(toDisplayJob(job));
  });
});
