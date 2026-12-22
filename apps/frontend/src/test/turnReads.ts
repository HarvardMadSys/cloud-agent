import { vi } from 'vitest';

import {
  getAgentJob,
  getAgentJobThread,
  listAllAgentThreadEvents,
  type AgentJobApi,
  type AgentThreadApi,
  type AgentThreadEventApi,
} from '@/lib/api/agents';
import { jobRow } from './agentJobs';

// The reads `useAgentJob` makes, for its tests: a stream that stays open and a workspace that is
// not there. Import this module before the hook.

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  endsEvents: (await importOriginal<typeof import('@/lib/api/agents')>()).endsEvents,
  getAgentJob: vi.fn(),
  getAgentJobGit: vi.fn(),
  getAgentJobGitMetadata: vi.fn(async () => ({ available: false })),
  getAgentJobThread: vi.fn(),
  // Not answered beside the turn's row: a test that wants that says so.
  listAgentThreadEvents: vi.fn(async () => Promise.reject(new Error('offline'))),
  listAllAgentThreadEvents: vi.fn(async () => []),
  streamAgentJob: vi.fn(() => new Promise(() => undefined)),
}));

/** The running first turn of a conversation. */
export function liveTurn(fields: Partial<AgentJobApi> = {}): AgentJobApi {
  return jobRow({
    id: 'live-job',
    thread_id: 'live-thread',
    turn_no: 1,
    revision: 1,
    state: 'running',
    conversation_state: 'running',
    current_attempt_id: 10,
    task_prompt: 'Fix it',
    title: 'Fix it',
    title_source: 'manual',
    runtime: 'codex',
    model: 'test',
    ...fields,
  });
}

/** Answer every read of `job`, its conversation's only turn, with `history` as its events. */
export function serveTurn(job: AgentJobApi, history: AgentThreadEventApi[] = []): void {
  vi.mocked(getAgentJob).mockResolvedValue(job);
  vi.mocked(getAgentJobThread).mockResolvedValue({
    thread_id: job.thread_id,
    jobs: [job],
    messages: [],
  } as unknown as AgentThreadApi);
  vi.mocked(listAllAgentThreadEvents).mockResolvedValue(history);
}
