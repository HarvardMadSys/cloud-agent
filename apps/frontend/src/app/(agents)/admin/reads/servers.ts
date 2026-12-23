import { getAgentRunnerHosts, type AgentRunnerHostPool } from '@/lib/api/admin';
import {
  getComputeAutomaticSetup,
  getComputeConnections,
  getComputeOperations,
  getComputeProviders,
  getComputeServers,
} from '@/lib/api/compute';

import { adminKept } from '../adminKept';
import { monotonicNow } from '../hosts/capacity';

/** Read by the Overview, Audit log, Servers and Settings. `readAtMs` is on the monotonic clock. */
export interface RunnerPoolRead {
  pool: AgentRunnerHostPool;
  readAtMs: number;
}
export const runnerPool = adminKept('runner-pool', async (signal): Promise<RunnerPoolRead> => {
  const pool = await getAgentRunnerHosts(signal);
  return { pool, readAtMs: monotonicNow() };
});
/** Read by the Overview, Servers, Settings, and every page that names a server. */
export const computeServers = adminKept('servers', (signal) => getComputeServers(signal));
export const computeProviders = adminKept('providers', () => getComputeProviders());
export const computeConnections = adminKept('connections', (signal) =>
  getComputeConnections(signal),
);
export const computeOperations = adminKept('operations', () => getComputeOperations());
export const automaticSetup = adminKept('automatic-setup', (signal) =>
  getComputeAutomaticSetup(signal),
);
