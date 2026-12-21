import type { AdminSandboxTrajectory, AdminSandboxTrajectoryEvent } from '@/lib/api/adminSandboxes';

function eventTime(event: AdminSandboxTrajectoryEvent): number {
  const parsed = Date.parse(event.created_at);
  return Number.isFinite(parsed) ? parsed : Number.MAX_SAFE_INTEGER;
}

export function orderedEvents(
  events: AdminSandboxTrajectoryEvent[],
): AdminSandboxTrajectoryEvent[] {
  return [...events].sort(
    (left, right) => eventTime(left) - eventTime(right) || left.id - right.id,
  );
}

export function mergeEvents(
  current: AdminSandboxTrajectoryEvent[],
  incoming: AdminSandboxTrajectoryEvent[],
): AdminSandboxTrajectoryEvent[] {
  const byId = new Map<number, AdminSandboxTrajectoryEvent>();
  for (const event of current) byId.set(event.id, event);
  for (const event of incoming) byId.set(event.id, event);
  return orderedEvents([...byId.values()]);
}

export function mergeRefresh(
  current: AdminSandboxTrajectory | null,
  next: AdminSandboxTrajectory,
): AdminSandboxTrajectory {
  if (!current) return { ...next, events: orderedEvents(next.events) };
  return {
    ...next,
    events: mergeEvents(current.events, next.events),
    // A refresh reads the first page. Keep the cursor reached by explicit
    // pagination so polling cannot make already-loaded history disappear.
    next_cursor: current.next_cursor,
  };
}
