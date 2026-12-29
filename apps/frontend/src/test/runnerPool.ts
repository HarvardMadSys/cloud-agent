import type { AgentRunnerHostPool } from '@/lib/api/admin';

export function runnerPool(overrides: Partial<AgentRunnerHostPool> = {}): AgentRunnerHostPool {
  return {
    execution_profile: 'untrusted-kata-v1',
    hosts: [],
    active_host: null,
    runtime_versions: {},
    host_settings_revision: 0,
    host_settings: {},
    host_setting_definitions: [],
    observed_at: null,
    ...overrides,
  };
}
