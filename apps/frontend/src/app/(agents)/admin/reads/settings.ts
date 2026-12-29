import { getSandboxArchiveSettings } from '@/lib/api/adminArchiveSettings';
import { getRuntimeUpgrades } from '@/lib/api/adminRuntimeUpgrades';
import { listAdminTokens } from '@/lib/api/adminTokens';

import { adminKept } from '../adminKept';

/** Null inside where the deployment keeps no archive settings. */
export const archiveSettings = adminKept('archive-settings', async (signal) => ({
  settings: await getSandboxArchiveSettings(signal),
}));
export const runtimeUpgrades = adminKept('runtime-upgrades', (signal) =>
  getRuntimeUpgrades(signal),
);
export const adminTokens = adminKept('tokens', (signal) => listAdminTokens(signal));
