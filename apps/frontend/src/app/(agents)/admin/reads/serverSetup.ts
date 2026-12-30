import { listAdminAuditLog, type AdminAuditLogEntry } from '@/lib/api/admin';
import {
  getComputeAutomaticSetup,
  getComputeConnections,
  getComputeProviders,
  getComputeSetups,
  type AutomaticComputeSetupStatus,
  type ComputeCatalog,
  type ComputeConnection,
  type ComputeSetup,
} from '@/lib/api/compute';

import { adminKept } from '../adminKept';

export interface ServerSetup {
  status: AutomaticComputeSetupStatus;
  setups: ComputeSetup[];
  catalog: ComputeCatalog;
  connections: ComputeConnection[];
  /** The last prepare run in the audit log, if it can be read. */
  prepared: AdminAuditLogEntry | null;
}

/**
 * What new servers are made with. It has a file of its own because the settings hold it from their
 * first load on.
 */
export const serverSetup = adminKept('server-setup', async (signal): Promise<ServerSetup> => {
  const [status, { setups }, catalog, { connections }, prepared] = await Promise.all([
    getComputeAutomaticSetup(signal),
    getComputeSetups(signal),
    getComputeProviders(signal),
    getComputeConnections(signal),
    listAdminAuditLog(
      { action: 'agent.compute.profile.automatic_create', actors: 'all', limit: 1 },
      signal,
    ).catch(() => null),
  ]);
  return { status, setups, catalog, connections, prepared: prepared?.entries[0] ?? null };
});
