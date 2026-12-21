import type { AgentRunnerHost } from '@/lib/api/admin';
import { runnerHost } from '@/test/runnerHost';

/** A runner host the measurement tests list: Kata, two slots, seen two seconds ago. */
export function host(overrides: Partial<AgentRunnerHost> = {}): AgentRunnerHost {
  return runnerHost({
    host: 'host-a',
    active: true,
    first_seen_at: '2026-09-21T09:00:00Z',
    last_seen_at: '2026-09-21T10:00:00Z',
    seconds_since_seen: 2,
    slots_total: 2,
    runner_version: '1.0.0',
    last_heartbeat_at: '2026-09-21T10:00:00Z',
    sandbox_runtime: 'io.containerd.kata.v2',
    ...overrides,
  });
}
