import { describe, expect, it } from 'vitest';

import type { AgentEvent, AgentJob } from '../types';
import { sandboxStart } from './sidebarFold';

function job(events: AgentEvent[], overrides: Partial<AgentJob> = {}): AgentJob {
  return {
    id: 'job-a',
    threadId: 'thread-a',
    title: 'Task',
    repo: 'owner/repository',
    state: 'running',
    conversationState: 'running',
    baseSha: 'abcdef1',
    branch: 'agent/task',
    runtime: 'claude-code',
    model: 'qwen-test',
    sandbox: 'container',
    attempts: [{ no: 1, status: 'live' }],
    currentAttemptNo: 1,
    turnNo: 1,
    events,
    diffFiles: [],
    gates: [],
    ...overrides,
  };
}

const started = (attemptNo = 1): AgentEvent => ({ kind: 'lifecycle', text: 'started', attemptNo });

describe('sandboxStart', () => {
  it('names a run whose sandbox has started and whose agent has not begun', () => {
    expect(
      sandboxStart(job([started(), { kind: 'lifecycle', text: 'workspace_ready', attemptNo: 1 }])),
    ).toBe(JSON.stringify(['job-a', 1]));
  });

  it('names nothing before the sandbox starts, or once the run is not running', () => {
    expect(sandboxStart(job([]))).toBeUndefined();
    expect(
      sandboxStart(job([{ kind: 'lifecycle', text: 'queued', attemptNo: 1 }])),
    ).toBeUndefined();
    expect(sandboxStart(job([started()], { state: 'done' }))).toBeUndefined();
    expect(sandboxStart(job([started()], { state: 'queued' }))).toBeUndefined();
    expect(sandboxStart(undefined)).toBeUndefined();
  });

  it.each<AgentEvent>([
    { kind: 'thinking', text: 'Reading the task', attemptNo: 1 },
    { kind: 'message', text: 'Starting with the tests.', attemptNo: 1 },
    { kind: 'tool_use', tool: 'Bash', detail: 'pytest -q', attemptNo: 1 },
  ])('names nothing once the agent has begun: $kind', (event) => {
    expect(sandboxStart(job([started(), event]))).toBeUndefined();
  });

  it('is still the start while only the reader has written into the run', () => {
    expect(
      sandboxStart(
        job([started(), { kind: 'user_message', text: 'Also check the docs', attemptNo: 1 }]),
      ),
    ).toBe(JSON.stringify(['job-a', 1]));
  });

  it('reads the current attempt alone, so a retry is a start of its own', () => {
    const first: AgentEvent[] = [
      started(1),
      { kind: 'message', text: 'The first attempt’s work', attemptNo: 1 },
    ];
    expect(
      sandboxStart(
        job([...first, started(2)], {
          currentAttemptNo: 2,
          attempts: [
            { no: 1, status: 'superseded' },
            { no: 2, status: 'live' },
          ],
        }),
      ),
    ).toBe(JSON.stringify(['job-a', 2]));
    // The retry's sandbox has not started yet: the first attempt's start is not it.
    expect(sandboxStart(job([started(1)], { currentAttemptNo: 2 }))).toBeUndefined();
  });
});
