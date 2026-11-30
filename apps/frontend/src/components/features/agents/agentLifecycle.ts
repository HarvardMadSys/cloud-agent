import type { AgentJobApi, AgentJobEventApi } from '@/lib/api/agents';

/** The lifecycle phases of an attempt that is running and has not begun publishing. */
export const ACTIVE_ATTEMPT_PHASES = new Set([
  'started',
  'checked_out',
  'context_restored',
  'setup',
  'workspace_preparing',
  'workspace_ready',
  'workspace_finalizing',
]);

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
    };
  }
  if (event.event_type !== 'lifecycle') return current;
  const phase = event.payload?.phase;
  if (typeof phase !== 'string') return current;
  if (ACTIVE_ATTEMPT_PHASES.has(phase)) {
    return {
      ...current,
      state: 'running',
      conversation_state: 'running',
      current_attempt_id: event.attempt_id,
    };
  }
  if (phase === 'publishing') {
    return {
      ...current,
      state: 'publishing',
      conversation_state: 'running',
      current_attempt_id: event.attempt_id,
    };
  }
  return current;
}
