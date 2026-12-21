import type { ProfilingRun } from '@/lib/api/adminMeasurements';

import { dateTime } from '../shared';

/**
 * A measurement run -- one switch-on to switch-off -- as a reader picks it:
 * when it started producing, and where.
 *
 * The catalogue row is created by the first delivered sample, so its creation
 * is when the run began producing, which is what a reader recognizes; the run
 * id stays in the tooltip.
 */
export function runLabel(run: Pick<ProfilingRun, 'created_at' | 'target'>): string {
  const host = run.target?.host;
  return `${dateTime(run.created_at, { form: 'short' })} · ${host ? host : 'all hosts'}`;
}
