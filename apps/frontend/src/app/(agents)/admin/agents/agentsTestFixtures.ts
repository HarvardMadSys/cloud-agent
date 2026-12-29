import type { AgentRunnerHost, AgentRunnerHostPool } from '@/lib/api/admin';
import type { RuntimeUpgradeItem, RuntimeUpgrades } from '@/lib/api/adminRuntimeUpgrades';
import { runnerHost } from '@/test/runnerHost';

/** A server with two versions of Claude Code, unless `over` says otherwise. */
export function server(host: string, over: Partial<AgentRunnerHost> = {}): AgentRunnerHost {
  return runnerHost({
    host,
    sandbox_runtime: 'io.containerd.kata.v2',
    runtime_versions: { 'claude-code': '2.1.220' },
    runtime_versions_available: { 'claude-code': ['2.1.220', '2.1.235'] },
    ...over,
  });
}

export function pool(over: Partial<AgentRunnerHostPool> = {}): AgentRunnerHostPool {
  return {
    hosts: [server('runner-a')],
    active_host: null,
    runtime_versions: {},
    execution_profile: 'untrusted-kata-v1',
    observed_at: '2026-10-08T00:00:00Z',
    host_settings: {},
    host_settings_revision: 0,
    host_setting_definitions: [],
    ...over,
  };
}

export function upgrades(
  runtimes: RuntimeUpgradeItem[],
  waitingOn: string[] = [],
): RuntimeUpgrades {
  return { runtimes, registry_waiting_on: waitingOn };
}

/** Claude Code with a newer release on npm. */
export function runtimeUpgrade(over: Partial<RuntimeUpgradeItem> = {}): RuntimeUpgradeItem {
  return {
    runtime: 'claude-code',
    current_version: '2.1.220',
    default_version: null,
    latest_version: '2.1.300',
    latest_error: null,
    update_available: true,
    upgrade: null,
    source: 'npm',
    publisher: null,
    ...over,
  };
}

type UpgradeProgress = NonNullable<RuntimeUpgradeItem['upgrade']>;

/** An update to 2.1.300 that is downloading, unless `over` says otherwise. */
export function upgradeProgress(over: Partial<UpgradeProgress> = {}): UpgradeProgress {
  return {
    version: '2.1.300',
    state: 'downloading',
    progress: 0,
    error: null,
    previous_version: null,
    activated_at: null,
    requested_at: null,
    kind: 'update',
    ...over,
  };
}
