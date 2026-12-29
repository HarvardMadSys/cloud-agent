import {
  getAgentRunnerHostCapacityHistory,
  getAgentRunnerHosts,
  type AgentRunnerHostPool,
  type CapacityRange,
} from '@/lib/api/admin';
import {
  getCloudLabAutoscaling,
  getCloudLabPreferredNodes,
  getComputeConnections,
  getComputeOperations,
  getComputeProviders,
  getComputeServers,
  getRetirementImpact,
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
export const autoScaling = adminKept('auto-scaling', (signal) => getCloudLabAutoscaling(signal));
/** The node types worth asking CloudLab for, and how many of each are free now. */
export const freeNodeTypes = adminKept('free-node-types', (signal) =>
  getCloudLabPreferredNodes(signal),
);
export const computeOperations = adminKept('operations', () => getComputeOperations());
/** One host's load over time. The last argument is its enrollment, which has a curve of its own. */
export const capacityHistory = adminKept(
  'capacity-history',
  (signal, host: string, range: CapacityRange, _epoch: string | null) =>
    getAgentRunnerHostCapacityHistory(host, range, signal),
);
/** What the release of a server would meet now. */
export const retirementImpact = adminKept('retirement-impact', (_signal, id: string) =>
  getRetirementImpact(id),
);
