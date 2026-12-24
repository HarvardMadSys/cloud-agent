// Rolling back is `setAgentRuntimeVersion` in `./admin`, which also replaces an update.

import type { ApiSchemas } from './generated';
import { jsonRequest, requestJson } from './request';
import type { Sent } from './sent';

const RUNTIME_UPGRADES = '/admin/agent/runtime-upgrades';

export type RuntimeUpgradeItem = Sent<ApiSchemas['RuntimeUpgradeItem']>;

export type RuntimeUpgrades = Sent<ApiSchemas['RuntimeUpgradesResponse']>;

export type RuntimeVersions = Sent<ApiSchemas['RuntimeVersionsResponse']>;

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
