// The identities a stored record is matched on, and the keys of the steps built
// from them. Identity is scoped to `jobId + attemptId`, because a retried turn
// repeats its tool ids and its native message ids.

import type { AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import { asRecord, asText } from './payload';
import type { StoredEvent } from './trajectorySteps';

export function scopeOf(event: StoredEvent): string {
  return `${jobIdOf(event)}:${event.attempt_id}`;
}

/** A conversation read labels its events; a job-scoped read does not. */
export function jobIdOf(event: StoredEvent): string {
  return (event as AgentThreadEventApi).job_id ?? '';
}

export function turnNoOf(event: StoredEvent): number {
  return (event as AgentThreadEventApi).turn_no ?? 1;
}

export function usageIdOf(payload: Record<string, unknown>): string {
  const value = payload.usage_id;
  return typeof value === 'string' ? value : '';
}

export function messageIdOf(payload: Record<string, unknown>): string {
  return typeof payload.native_item_id === 'string' ? payload.native_item_id : usageIdOf(payload);
}

export function callIdOf(event: StoredEvent): string {
  const payload = asRecord(event.payload);
  return event.event_type === 'tool_use' ? asText(payload.id) : '';
}

export function resultCallIdOf(event: AgentThreadEventApi | AgentJobEventApi): string {
  const payload = asRecord(event.payload);
  return event.event_type === 'tool_result' ? asText(payload.tool_use_id) : '';
}

export function assistantKeyOf(event: StoredEvent, usageId: string): string {
  return usageId
    ? `assistant:${jobIdOf(event)}:${event.attempt_id}:${usageId}`
    : `assistant:${jobIdOf(event)}:${event.attempt_id}:event:${event.id}`;
}

// Adapted tool rows can address their diagnostic step without constructing the
// rest of the trajectory. Native protocol rows supply their projected call id.
export function toolStepKey(event: StoredEvent, callId = callIdOf(event)): string {
  const scope = `tool:${jobIdOf(event)}:${event.attempt_id}`;
  // A call with no recorded id has no identity to share, so the record's own
  // event id keeps it a step of its own instead of folding it into the call
  // that happened to be stored before it.
  return callId ? `${scope}:${callId}` : `${scope}:event:${event.id}`;
}
