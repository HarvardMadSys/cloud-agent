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
/** A reading may arrive up to 90 seconds after it was taken: the newest minutes are read again. */
const LATE_READINGS_MS = 5 * 60_000;

/** From which minute on a curve that is held lacks points. */
const lacksSince = ({ until }: AgentHostCapacityHistory) =>
  new Date(Date.parse(until) - LATE_READINGS_MS).toISOString();

/** The curve `held`, with what is new in `now`; null once the host has enrolled again. */
function curveUpToNow(
  held: AgentHostCapacityHistory,
  now: AgentHostCapacityHistory,
): AgentHostCapacityHistory | null {
  if (now.capacity_epoch !== held.capacity_epoch) return null;
  const begins = Date.parse(now.since);
  // An older server sends every point, and then none of the held ones is before the first.
  const joins = Date.parse(now.points[0]?.bucket_at ?? now.until);
  const before = held.points.filter(({ bucket_at }) => {
    const at = Date.parse(bucket_at);
    return at >= begins && at < joins;
  });
  return { ...now, points: [...before, ...now.points] };
}
/**
 * One host's load over time. The last argument is its enrollment, which has a curve of its own. A
 * day has 1,441 points and one is new each minute, so a curve that is held is read on from its end.
 */
export const capacityHistory = adminKept(
  'capacity-history',
  (signal, host: string, range: CapacityRange, _epoch: string | null) =>
    getAgentRunnerHostCapacityHistory(host, range, signal),
  undefined,
  async (held, signal, host, range) => {
    const now = await getAgentRunnerHostCapacityHistory(host, range, signal, lacksSince(held));
    return curveUpToNow(held, now) ?? getAgentRunnerHostCapacityHistory(host, range, signal);
  },
);
/** What the release of a server would meet now. */
export const retirementImpact = adminKept('retirement-impact', (_signal, id: string) =>
  getRetirementImpact(id),
);
