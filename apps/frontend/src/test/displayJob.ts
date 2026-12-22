import type { AgentJob } from '@/components/features/agents/types';
import { TEST_CONNECTION } from './connectionConfig';
import { soleTurnConversationState } from './conversationState';

/** A task's only turn as the page reads it, settled unless `state` says otherwise. */
export function displayJob(overrides: Partial<AgentJob> = {}): AgentJob {
  const { id = 'ajob_1', state = 'done' } = overrides;
  return {
    id,
    threadId: id,
    turnNo: 1,
    title: 'Current task',
    prompt: 'Fix the issue',
    state,
    conversationState: soleTurnConversationState(state),
    repo: 'owner/repository',
    baseRef: 'dev',
    baseSha: 'abcdef1',
    branch: 'agent/task',
    runtime: 'claude-code',
    model: 'qwen-test',
    modelConnectionId: TEST_CONNECTION,
    attempts: [{ no: 1, status: state === 'running' ? 'live' : 'finished' }],
    currentAttemptNo: 1,
    events: [],
    diffFiles: [],
    ...overrides,
  };
}
