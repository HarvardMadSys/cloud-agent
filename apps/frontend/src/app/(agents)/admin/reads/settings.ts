import { getSandboxArchiveSettings } from '@/lib/api/adminArchiveSettings';

import { adminKept } from '../adminKept';

/** Null inside where the deployment keeps no archive settings. */
export const archiveSettings = adminKept('archive-settings', async (signal) => ({
  settings: await getSandboxArchiveSettings(signal),
}));
