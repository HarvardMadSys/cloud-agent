import type { ProfilingRun } from '@/lib/api/adminMeasurements';

import { dateTime } from '../shared';

/** When the run started producing (its row is created by the first delivered sample), and where. */
export function runLabel(
  run: Pick<ProfilingRun, 'created_at' | 'target'>,
  /** The name of each host's server. */
  servers?: ReadonlyMap<string, string>,
): string {
  const host = run.target?.host;
  return `${dateTime(run.created_at, { form: 'short' })} · ${host ? (servers?.get(host) ?? host) : 'all servers'}`;
}
