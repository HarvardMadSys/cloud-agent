import type { AgentRunnerHost, HostSettingDefinition, HostSettingValues } from '@/lib/api/admin';

import type { RunnerPoolRead } from '../reads/servers';

export interface PoolSnapshot {
  hosts: AgentRunnerHost[];
  executionProfile: string;
  activeHost: string | null;
  /** Runtime settings set for every server. */
  hostSettings: HostSettingValues;
  /** Every runtime setting an admin may set. */
  hostSettingDefinitions: HostSettingDefinition[];
  observedAt: string | null;
  /** A monotonic reading taken when this snapshot was read. */
  readAtMs: number;
}

/** The runner pool as the Servers page keeps it. */
export function snapshotOf({ pool, readAtMs }: RunnerPoolRead): PoolSnapshot {
  return {
    hosts: pool.hosts,
    executionProfile: pool.execution_profile,
    activeHost: pool.active_host,
    hostSettings: pool.host_settings,
    hostSettingDefinitions: pool.host_setting_definitions,
    observedAt: pool.observed_at,
    readAtMs,
  };
}
