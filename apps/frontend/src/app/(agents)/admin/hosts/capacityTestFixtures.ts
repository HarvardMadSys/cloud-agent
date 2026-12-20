// Fixtures shared by the capacity tests: one capacity observation, the
// container inventory it carries, the enrolled host that reports it, and `AT`,
// an instant in the hour the tests are set in.

import type {
  AgentHostCapacity,
  AgentHostCapacityInventory,
  AgentRunnerHost,
} from '@/lib/api/admin';
import { runnerHost } from '@/test/runnerHost';

export const GIB = 1024 ** 3;

export function inventory(
  over: Partial<AgentHostCapacityInventory> = {},
): AgentHostCapacityInventory {
  return {
    namespace: 'example-agent-kata',
    status: 'available',
    running: 3,
    stopped: 7,
    other_states: { created: 0, paused: 0, restarting: 0, removing: 0, dead: 0 },
    reason: null,
    duplicate_sandbox_id: false,
    ...over,
  };
}

/**
 * An observation with no storage reading, because that is what most of these
 * tests are about.
 *
 * Every caller that does not care about storage is then also asserting that
 * its absence does not disturb CPU, memory or the sandbox counts.
 */
export function capacity(over: Partial<AgentHostCapacity> = {}): AgentHostCapacity {
  return {
    schema_version: 1,
    source: 'linux_host_proc_and_docker_list',
    sample_id: 'sample-1',
    linux_boot_id: 'boot-a',
    cpu_percent: 37.24,
    cpu_logical_count: 32,
    cpu_window_seconds: 30,
    cpu_missing_reason: null,
    memory_total_bytes: 128 * GIB,
    memory_available_bytes: 86 * GIB,
    memory_used_bytes: 42 * GIB,
    memory_used_percent: 32.8,
    memory_missing_reason: null,
    storage_total_bytes: null,
    storage_free_bytes: null,
    storage_available_bytes: null,
    storage_used_bytes: null,
    storage_used_percent: null,
    storage_source: null,
    storage_target: null,
    storage_missing_reason: 'not_reported',
    inventory: inventory(),
    received_at: '2026-09-11T12:34:31Z',
    sampled_at: '2026-09-11T12:34:01Z',
    sample_age_seconds: 30,
    freshness: 'fresh',
    ...over,
  };
}

export function host(over: Partial<AgentRunnerHost> = {}): AgentRunnerHost {
  return runnerHost({
    first_seen_at: '2026-08-01T00:00:00Z',
    last_seen_at: '2026-09-11T12:34:31Z',
    seconds_since_seen: 12,
    slots_used: 2,
    sandbox_runtime: 'io.containerd.kata.v2',
    capacity_epoch: 'epoch-1',
    capacity: capacity(),
    ...over,
  });
}

export const AT = (minute: number, second = 0): string =>
  new Date(Date.UTC(2026, 8, 11, 12, minute, second)).toISOString();
