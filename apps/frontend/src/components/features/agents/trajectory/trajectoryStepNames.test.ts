import { describe, expect, it } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import { buildTrajectorySteps } from './trajectorySteps';

// What the projection hands the views for a call: a key they say in the
// reader's language, or the name the record carries. The parsers read
// `toolName`, so only a recorded name may fill it.
function call(payload: Record<string, unknown>): AgentThreadEventApi {
  return {
    id: 1,
    attempt_id: 1,
    seq: 1,
    event_type: 'tool_use',
    payload: { id: 'call_1', input: {}, ...payload },
    created_at: '2026-08-19T10:00:00.000Z',
    job_id: 'a',
    turn_no: 1,
  };
}

const idle = { isAttemptActive: () => false };

describe('buildTrajectorySteps names a call', () => {
  it('by the name its record carries, with no key to translate', () => {
    const [step] = buildTrajectorySteps([call({ name: 'Bash' })], idle);

    expect(step).toMatchObject({ label: 'Bash', toolName: 'Bash' });
    expect(step.labelKey).toBeUndefined();
  });

  it('as a shell command when Codex records commandExecution, which the parsers still read', () => {
    const [step] = buildTrajectorySteps([call({ name: 'commandExecution' })], idle);

    expect(step).toMatchObject({ label: 'Shell', labelKey: 'shell', toolName: 'commandExecution' });
  });

  it('by a key alone when its record names no tool, leaving the parsers no display word', () => {
    const [step] = buildTrajectorySteps([call({})], idle);

    expect(step).toMatchObject({ label: 'tool', labelKey: 'unnamedTool' });
    expect(step.toolName).toBeUndefined();
  });
});
