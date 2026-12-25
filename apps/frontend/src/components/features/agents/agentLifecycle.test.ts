import { describe, expect, it } from 'vitest';

import type { AgentJobApi, AgentJobEventApi } from '@/lib/api/agents';

import { applyAgentLifecycleEvent } from './agentLifecycle';

const JOB = {
  state: 'queued',
  conversation_state: 'queued',
  current_attempt_id: 10,
} as AgentJobApi;

function lifecycle(attemptId: number, phase: string): AgentJobEventApi {
  return {
    id: attemptId,
    attempt_id: attemptId,
    seq: 1,
    event_type: 'lifecycle',
    payload: { phase },
    created_at: null,
  };
}

function superseded(attemptId: number): AgentJobEventApi {
  return {
    id: attemptId,
    attempt_id: attemptId,
    seq: 2,
    event_type: 'attempt_superseded',
    payload: { attempt_no: 1, reason: 'lease_expired' },
    created_at: null,
  };
}

describe('applyAgentLifecycleEvent', () => {
  it('keeps telemetry on the attempt it was recorded for across supersede and replacement events', () => {
    const snapshot = {
      ...JOB,
      task_prompt: 'test',
      telemetry_attempt_id: 10,
      attempt_telemetry: [
        {
          attempt_id: 10,
          attempt_no: 1,
          continuity_mode: null,
          context_status: 'lost' as const,
          started_at: null,
          duration_ms: 3_000,
        },
      ],
    };
    const requeued = applyAgentLifecycleEvent(snapshot, superseded(10));
    const replacement = applyAgentLifecycleEvent(requeued, lifecycle(11, 'started'));
    expect(replacement.telemetry_attempt_id).toBe(10);
    expect(replacement.attempt_telemetry).toBe(snapshot.attempt_telemetry);
  });

  it('moves the cached job to the replacement attempt before workspace readiness', () => {
    const started = applyAgentLifecycleEvent(JOB, lifecycle(11, 'started'));

    expect(started.state).toBe('running');
    expect(started.conversation_state).toBe('running');
    expect(started.current_attempt_id).toBe(11);

    const ready = applyAgentLifecycleEvent(started, lifecycle(11, 'workspace_ready'));
    expect(ready.current_attempt_id).toBe(11);
  });

  it('waits for the sign-in from the attempt’s word that it does to its word that it goes on', () => {
    const waiting = applyAgentLifecycleEvent(JOB, lifecycle(11, 'subscription_sign_in_waiting'));
    expect(waiting).toMatchObject({
      state: 'running',
      current_attempt_id: 11,
      waiting_for_sign_in: true,
    });
    // A message sent into the turn, or another record, does not end the wait.
    expect(applyAgentLifecycleEvent(waiting, lifecycle(11, 'sandbox_incident'))).toBe(waiting);

    const signedIn = applyAgentLifecycleEvent(waiting, lifecycle(11, 'subscription_signed_in'));
    expect(signedIn.waiting_for_sign_in).toBe(false);
    const requeued = applyAgentLifecycleEvent(waiting, superseded(11));
    expect(requeued.waiting_for_sign_in).toBe(false);
    const replaced = applyAgentLifecycleEvent(waiting, lifecycle(12, 'started'));
    expect(replaced.waiting_for_sign_in).toBe(false);
  });

  it('invalidates cached readiness as soon as an attempt is superseded', () => {
    const ready = applyAgentLifecycleEvent(JOB, lifecycle(10, 'workspace_ready'));
    const requeued = applyAgentLifecycleEvent(ready, superseded(10));

    expect(requeued.state).toBe('queued');
    expect(requeued.conversation_state).toBe('queued');
    expect(requeued.current_attempt_id).toBeNull();

    const replacement = applyAgentLifecycleEvent(ready, lifecycle(11, 'workspace_ready'));
    expect(applyAgentLifecycleEvent(replacement, superseded(10))).toBe(replacement);
  });
});
