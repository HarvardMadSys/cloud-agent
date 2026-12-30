import { adminKept } from '../adminKept';

/**
 * What new servers are made with. The settings hold it from their first load on, so its requests
 * are in a file that comes with the first read.
 */
export const serverSetup = adminKept('server-setup', async (signal) =>
  (await import('./connections')).readServerSetup(signal),
);
