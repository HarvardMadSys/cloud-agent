import { listAdminAuditLog, type AdminAuditLogEntry } from '@/lib/api/admin';
import {
  getCloudLabAutoscaling,
  getComputeAutomaticSetup,
  getComputeConnections,
  getComputeProviders,
  getComputeServers,
  getComputeSetups,
  type AutomaticComputeSetupStatus,
  type ComputeCatalog,
  type ComputeConnection,
  type ComputeSetup,
} from '@/lib/api/compute';

import { adminKept } from '../adminKept';

/** What uses an account or an SSH key. */
export interface ConnectionUses {
  /** Every new server signs in with this key. */
  newServers: boolean;
  autoscaling: boolean;
  setup: boolean;
  servers: { id: string; name: string }[];
}

/** What a new server is made of. */
export interface ServerChoices {
  catalog: ComputeCatalog;
  connections: ComputeConnection[];
}

export interface SavedConnections extends ServerChoices {
  /** By the connection's ID. One that nothing uses is not in it. */
  uses: Record<string, ConnectionUses>;
}

/**
 * The saved accounts and SSH keys, with what uses each. The control plane refuses to remove one
 * that a server's records name, so a server keeps its accounts until it is removed, also after it
 * has ended. Server setup names the key of the control plane's machine for its next run. Where the
 * read of auto-scaling or of the setup fails it names nothing: the control plane still refuses.
 */
export const savedConnections = adminKept(
  'saved-connections',
  async (signal): Promise<SavedConnections> => {
    const [catalog, { connections }, { allocations }, autoscaling, setup] = await Promise.all([
      getComputeProviders(signal),
      getComputeConnections(signal),
      getComputeServers(signal),
      getCloudLabAutoscaling(signal).catch(() => null),
      getComputeAutomaticSetup(signal).catch(() => null),
    ]);
    const uses: Record<string, ConnectionUses> = {};
    const of = (id: string) =>
      (uses[id] ??= { newServers: false, autoscaling: false, setup: false, servers: [] });
    if (catalog.ssh_connection_id) of(catalog.ssh_connection_id).newServers = true;
    const pool = autoscaling?.policy.connection_id;
    if (pool) of(pool).autoscaling = true;
    const control = setup?.defaults?.control.connection_id;
    if (control) of(control).setup = true;
    for (const { id, name, connection_id, ssh_connection_id } of allocations)
      for (const connection of new Set([connection_id, ssh_connection_id]))
        if (connection) of(connection).servers.push({ id, name });
    return { catalog, connections, uses };
  },
);

/** Every saved server setup, ready or not, and what uses it. */
export const computeSetups = adminKept('setups', async (signal) => {
  const { setups } = await getComputeSetups(signal);
  return setups;
});

/** {@link ServerChoices} alone, for the page that adds a server. */
export const serverChoices = adminKept('server-choices', async (signal): Promise<ServerChoices> => {
  const [catalog, { connections }] = await Promise.all([
    getComputeProviders(signal),
    getComputeConnections(signal),
  ]);
  return { catalog, connections };
});

/** The settings of the last run alone, for a run that is about to start. */
export const setupStatus = adminKept('setup-status', getComputeAutomaticSetup);

export interface ServerSetup {
  status: AutomaticComputeSetupStatus;
  setups: ComputeSetup[];
  catalog: ComputeCatalog;
  connections: ComputeConnection[];
  /** The last prepare run in the audit log, if it can be read. */
  prepared: AdminAuditLogEntry | null;
}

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
