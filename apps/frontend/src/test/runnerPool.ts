import type { AgentRunnerHostPool } from '@/lib/api/admin';

/** The runner pool as the control plane sends it, with no host and nothing set. */
export function runnerPool(overrides: Partial<AgentRunnerHostPool> = {}): AgentRunnerHostPool {
  return {
    execution_profile: 'untrusted-kata-v1',
    hosts: [],
    active_host: null,
    runtime_versions: {},
    host_settings: {},
    host_setting_definitions: [],
    observed_at: null,
    ...overrides,
  };
}
