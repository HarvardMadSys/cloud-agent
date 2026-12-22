// Rolling back is `setAgentRuntimeVersion` in `./admin`, which also replaces an update.

import { jsonRequest, requestJson } from './request';

const RUNTIME_UPGRADES = '/admin/agent/runtime-upgrades';

interface RuntimeUpgradeProgress {
  version: string;
  state: 'downloading' | 'updated' | 'failed';
  /** The mean of the online servers' progress, 0–100. */
  progress: number;
  error: string | null;
  /** Null is each server's default. */
  previous_version: string | null;
  activated_at: string | null;
  /** `selection`: a version an admin chose that a server could not download. */
  kind: 'update' | 'selection';
}

export interface RuntimeUpgradeItem {
  runtime: string;
  /** Null when servers disagree. */
  current_version: string | null;
  latest_version: string | null;
  latest_error: string | null;
  update_available: boolean;
  upgrade: RuntimeUpgradeProgress | null;
  /** `release`: its vendor's own releases, which no image carries. */
  source?: 'npm' | 'release';
  publisher?: string | null;
}

export interface RuntimeUpgrades {
  runtimes: RuntimeUpgradeItem[];
  /** Online servers not yet reporting the saved registry; no update starts until it is empty. */
  registry_waiting_on: string[];
}

export interface RuntimeVersions {
  runtime: string;
  /** Stable releases, newest first. */
  versions: string[];
  /** npm's message when the whole package is deprecated. */
  deprecated: string | null;
  error: string | null;
}

export async function getRuntimeVersions(
  runtime: string,
  signal?: AbortSignal,
): Promise<RuntimeVersions> {
  return requestJson(`${RUNTIME_UPGRADES}/${encodeURIComponent(runtime)}/versions`, { signal });
}

export async function getRuntimeUpgrades(signal?: AbortSignal): Promise<RuntimeUpgrades> {
  return requestJson(RUNTIME_UPGRADES, { signal });
}

export async function requestRuntimeUpgrade(
  runtime: string,
  version: string,
): Promise<RuntimeUpgrades> {
  return requestJson(RUNTIME_UPGRADES, jsonRequest('POST', { runtime, version }));
}
