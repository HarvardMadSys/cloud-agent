import type { AgentJobApi, AgentJobEventApi } from '@/lib/api/agents';

/** The lifecycle phases of an attempt that is running. */
const ACTIVE_ATTEMPT_PHASES = new Set([
  'started',
  'checked_out',
  'setup',
  'workspace_preparing',
  'workspace_ready',
  'subscription_signed_in',
]);

/** The attempt waits for its owner to sign in to its agent; the next phase ends the wait. */
const SIGN_IN_WAITING = 'subscription_sign_in_waiting';

/** Apply one live attempt-state event to the cached owner-facing job row. */
export function applyAgentLifecycleEvent(
  current: AgentJobApi,
  event: AgentJobEventApi,
): AgentJobApi {
  if (event.event_type === 'attempt_superseded') {
    if (current.current_attempt_id !== event.attempt_id) return current;
    return {
      ...current,
      state: 'queued',
      conversation_state: 'queued',
      current_attempt_id: null,
      waiting_for_sign_in: false,
    };
  }
  if (event.event_type !== 'lifecycle') return current;
  const phase = event.payload?.phase;
  if (typeof phase !== 'string') return current;
  const waits = phase === SIGN_IN_WAITING;
  if (waits || ACTIVE_ATTEMPT_PHASES.has(phase)) {
    return {
      ...current,
      state: 'running',
      conversation_state: 'running',
      current_attempt_id: event.attempt_id,
      waiting_for_sign_in: waits,
    };
  }
  return current;
}
