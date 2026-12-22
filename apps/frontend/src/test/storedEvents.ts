import type { AgentThreadEventApi } from '@/lib/api/agents';

/** One stored event of the first attempt of turn 1. */
export function stored(
  id: number,
  event_type: string,
  payload: Record<string, unknown> | null,
  overrides: Partial<AgentThreadEventApi> = {},
): AgentThreadEventApi {
  return {
    id,
    job_id: 'job-1',
    turn_no: 1,
    attempt_id: 1,
    seq: id,
    event_type,
    payload,
    created_at: null,
    ...overrides,
  };
}

/** The same on a clock: event `id` was stored that many seconds into 10:00. */
export function storedOnClock(
  id: number,
  event_type: string,
  payload: Record<string, unknown>,
  overrides: Partial<AgentThreadEventApi> = {},
): AgentThreadEventApi {
  const created_at = new Date(Date.UTC(2026, 7, 19, 10, 0, id)).toISOString();
  return stored(id, event_type, payload, { created_at, ...overrides });
}

/** A message of turn 1, or whatever `overrides` make of it. */
export function event(
  overrides: Partial<AgentThreadEventApi> & { id: number },
): AgentThreadEventApi {
  return {
    ...stored(overrides.id, 'message', {}),
    created_at: '2026-08-19T10:00:00.000Z',
    job_id: 'ajob_1',
    ...overrides,
  };
}

/** A call and, once it has one, its result. */
export function call(
  id: number,
  name: string,
  input: unknown,
  result?: { content: string; is_error?: boolean },
  extra: Record<string, unknown> = {},
): AgentThreadEventApi[] {
  const events = [
    event({ id: id * 2, event_type: 'tool_use', payload: { id: `t${id}`, name, input, ...extra } }),
  ];
  if (result) {
    const payload = { tool_use_id: `t${id}`, ...result };
    events.push(event({ id: id * 2 + 1, event_type: 'tool_result', payload }));
  }
  return events;
}
