import type { AdminSandboxHistory, AdminSandboxHistoryEvent } from '@/lib/api/adminSandboxes';

function eventTime(event: AdminSandboxHistoryEvent): number {
  const parsed = Date.parse(event.created_at);
  return Number.isFinite(parsed) ? parsed : Number.MAX_SAFE_INTEGER;
}

export function orderedEvents(events: AdminSandboxHistoryEvent[]): AdminSandboxHistoryEvent[] {
  return [...events].sort(
    (left, right) => eventTime(left) - eventTime(right) || left.id - right.id,
  );
}

const changeAt = ({ created_at, from_state, to_state }: AdminSandboxHistoryEvent) =>
  [created_at, from_state, to_state].join(' ');

/**
 * The events without those that say another one again. The database records each change of a state,
 * at the same moment as the event of whatever made it: `deletion_state_changed` with
 * `deletion_completed`, for example.
 */
export function withoutRepeats(events: AdminSandboxHistoryEvent[]): AdminSandboxHistoryEvent[] {
  const byDatabase = ({ event_type: type, to_state: to }: AdminSandboxHistoryEvent) =>
    type.endsWith('_changed') && to !== null;
  const told = new Set(events.filter((event) => !byDatabase(event)).map(changeAt));
  return events.filter((event) => !byDatabase(event) || !told.has(changeAt(event)));
}

export function mergeEvents(
  current: AdminSandboxHistoryEvent[],
  incoming: AdminSandboxHistoryEvent[],
): AdminSandboxHistoryEvent[] {
  const byId = new Map<number, AdminSandboxHistoryEvent>();
  for (const event of current) byId.set(event.id, event);
  for (const event of incoming) byId.set(event.id, event);
  return orderedEvents([...byId.values()]);
}

export function mergeRefresh(
  current: AdminSandboxHistory | null,
  next: AdminSandboxHistory,
): AdminSandboxHistory {
  if (!current) return { ...next, events: orderedEvents(next.events) };
  return {
    ...next,
    events: mergeEvents(current.events, next.events),
    // A refresh reads the first page. Keep the cursor reached by explicit
    // pagination so polling cannot make already-loaded history disappear.
    next_cursor: current.next_cursor,
  };
}
