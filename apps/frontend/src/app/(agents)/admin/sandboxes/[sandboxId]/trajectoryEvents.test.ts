import { SANDBOX_DEFAULTS } from '@/test/adminSandboxes';
import { describe, expect, it } from 'vitest';

import type {
  AdminSandbox,
  AdminSandboxTrajectory,
  AdminSandboxTrajectoryEvent,
} from '@/lib/api/adminSandboxes';

import { mergeEvents, mergeRefresh, orderedEvents } from './trajectoryEvents';

function event(
  id: number,
  createdAt: string,
  eventType = 'sandbox.event',
): AdminSandboxTrajectoryEvent {
  return {
    id,
    generation: 1,
    event_type: eventType,
    from_state: null,
    to_state: null,
    source: 'system',
    actor_id: null,
    created_at: createdAt,
    details: {},
  };
}

function sandbox(state: AdminSandbox['state']): AdminSandbox {
  return {
    ...SANDBOX_DEFAULTS,
    id: 'sandbox-one',
    origin_thread_id: 'thread-one',
    title: null,
    repo: null,
    project_name: null,
    project_repositories: [],
    user_id: 'owner-one',
    host: 'host-one',
    container_id: 'container-one',
    container_name: 'agent-sandbox-one',
    runtime_id: 'codex',
    runtime_version: null,
    execution_profile: 'trusted-v1',
    state,
    memory_limit: '4g',
    cpu_limit: '2',
    member_count: 1,
    active_attempt_count: 0,
    created_at: '2026-10-10T09:00:00Z',
    last_activity_at: '2026-10-10T09:00:00Z',
    idle_deadline: null,
    updated_at: '2026-10-10T09:00:00Z',
    host_last_heartbeat_at: null,
  };
}

function trajectory(
  events: AdminSandboxTrajectoryEvent[],
  overrides: Partial<AdminSandboxTrajectory> = {},
): AdminSandboxTrajectory {
  return {
    sandbox: sandbox('stopped'),
    members: [],
    member_history_count: 0,
    member_history_truncated: false,
    latest_checkpoint: null,
    events,
    observed_at: '2026-10-10T10:00:00Z',
    next_cursor: null,
    ...overrides,
  };
}

const ids = (events: AdminSandboxTrajectoryEvent[]) => events.map((each) => each.id);

describe('orderedEvents', () => {
  it('orders by creation time, then by id, and puts unreadable times last', () => {
    const events = [
      event(5, 'not a time'),
      event(4, '2026-10-10T09:02:00Z'),
      event(3, ''),
      event(2, '2026-10-10T09:01:00Z'),
      event(1, '2026-10-10T09:02:00Z'),
    ];
    expect(ids(orderedEvents(events))).toEqual([2, 1, 4, 3, 5]);
  });

  it('returns a new array and leaves its argument as it was', () => {
    const events = [event(2, '2026-10-10T09:01:00Z'), event(1, '2026-10-10T09:00:00Z')];
    const ordered = orderedEvents(events);
    expect(ordered).not.toBe(events);
    expect(ids(events)).toEqual([2, 1]);
  });
});

describe('mergeEvents', () => {
  it('keeps one event per id, the incoming one, in order', () => {
    const current = [event(1, '2026-10-10T09:00:00Z', 'old'), event(3, '2026-10-10T09:03:00Z')];
    const incoming = [event(2, '2026-10-10T09:01:00Z'), event(1, '2026-10-10T09:00:00Z', 'new')];
    const merged = mergeEvents(current, incoming);
    expect(ids(merged)).toEqual([1, 2, 3]);
    expect(merged[0].event_type).toBe('new');
  });
});

describe('mergeRefresh', () => {
  it('takes the refresh whole, its events ordered, when nothing is loaded yet', () => {
    const next = trajectory([event(2, '2026-10-10T09:01:00Z'), event(1, '2026-10-10T09:00:00Z')], {
      next_cursor: 'page-2',
    });
    expect(mergeRefresh(null, next)).toEqual({ ...next, events: [next.events[1], next.events[0]] });
  });

  it('takes the refreshed sandbox, merges the events and keeps the cursor already reached', () => {
    const current = trajectory(
      [event(1, '2026-10-10T09:00:00Z'), event(2, '2026-10-10T09:01:00Z')],
      {
        next_cursor: 'page-3',
      },
    );
    const next = trajectory([event(3, '2026-10-10T09:02:00Z'), event(2, '2026-10-10T09:01:00Z')], {
      sandbox: sandbox('cold'),
      observed_at: '2026-10-10T10:05:00Z',
      next_cursor: 'page-2',
    });
    const merged = mergeRefresh(current, next);
    expect(merged.sandbox.state).toBe('cold');
    expect(merged.observed_at).toBe('2026-10-10T10:05:00Z');
    expect(ids(merged.events)).toEqual([1, 2, 3]);
    expect(merged.next_cursor).toBe('page-3');
  });

  it('keeps a loaded history complete: no cursor stays no cursor', () => {
    const current = trajectory([event(1, '2026-10-10T09:00:00Z')]);
    const next = trajectory([event(1, '2026-10-10T09:00:00Z')], { next_cursor: 'page-2' });
    expect(mergeRefresh(current, next).next_cursor).toBeNull();
  });
});
