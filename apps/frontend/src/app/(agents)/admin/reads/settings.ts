import { getSandboxArchiveSettings } from '@/lib/api/adminArchiveSettings';
import { listOperatorModelConnections } from '@/lib/api/adminOperatorModels';
import { listAdminTokens } from '@/lib/api/adminTokens';

import { adminKept } from '../adminKept';

/** Null inside where the deployment keeps no archive settings. */
export const archiveSettings = adminKept('archive-settings', async (signal) => ({
  settings: await getSandboxArchiveSettings(signal),
}));
export const providedConnections = adminKept('provided-connections', (signal) =>
  listOperatorModelConnections(signal),
);
export const adminTokens = adminKept('tokens', (signal) => listAdminTokens(signal));
