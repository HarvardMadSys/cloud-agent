import {
  getAgentRunnerHostCapacityHistory,
  getAgentRunnerHosts,
  type AgentHostCapacityHistory,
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
  getComputeSetups,
  getRetirementImpact,
  type CloudLabAutoscalingSnapshot,
} from '@/lib/api/compute';
import { monotonicNow } from '@/lib/monotonicNow';

import { adminKept } from '../adminKept';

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
/** Every saved server setup, ready or not, and what uses it. */
export const computeSetups = adminKept('setups', async (signal) => {
  const { setups } = await getComputeSetups(signal);
  return setups;
});
/** The node types worth asking CloudLab for, and how many of each are free now. */
export const freeNodeTypes = adminKept('free-node-types', (signal) =>
  getCloudLabPreferredNodes(signal),
);
/** The pool, and when its answer came, on the monotonic clock. */
export type PoolAnswer = CloudLabAutoscalingSnapshot & { readAtMs: number };
/** Every answer about the pool that is shown goes through this, a change's too. */
export const answeredNow = (pool: CloudLabAutoscalingSnapshot): PoolAnswer => ({
  ...pool,
  readAtMs: monotonicNow(),
});
export const autoScaling = adminKept('auto-scaling', async (signal) =>
  answeredNow(await getCloudLabAutoscaling(signal)),
);
export const computeOperations = adminKept('operations', () => getComputeOperations());
/** A reading may arrive up to 90 seconds after it was taken, so the newest minutes are read again. */
const LATE_READINGS_MS = 5 * 60_000;

/** The curve up to now, from the one read before: a day has 1,441 points, and one is new a minute. */
async function curveUpToNow(
  last: AgentHostCapacityHistory,
  signal: AbortSignal,
  host: string,
  range: CapacityRange,
): Promise<AgentHostCapacityHistory> {
  const from = new Date(Date.parse(last.until) - LATE_READINGS_MS).toISOString();
  const now = await getAgentRunnerHostCapacityHistory(host, range, signal, from);
  // The host enrolled again, and none of the points kept are the new enrollment's.
  if (now.capacity_epoch !== last.capacity_epoch)
    return getAgentRunnerHostCapacityHistory(host, range, signal);
  const begins = Date.parse(now.since);
  // An older server sends every point, and then none of the kept ones is before the first.
  const joins = Date.parse(now.points[0]?.bucket_at ?? now.until);
  const kept = last.points.filter(({ bucket_at }) => {
    const at = Date.parse(bucket_at);
    return at >= begins && at < joins;
  });
  return { ...now, points: [...kept, ...now.points] };
}
/** One host's load over time. The last argument is its enrollment, which has a curve of its own. */
export const capacityHistory = adminKept(
  'capacity-history',
  (signal, host: string, range: CapacityRange, _epoch: string | null) =>
    getAgentRunnerHostCapacityHistory(host, range, signal),
  undefined,
  curveUpToNow,
);
/** What the release of a server would meet now. */
export const retirementImpact = adminKept('retirement-impact', (_signal, id: string) =>
  getRetirementImpact(id),
);
