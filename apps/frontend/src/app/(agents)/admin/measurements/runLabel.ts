import { clockTime } from '@/components/features/admin/dates';
import type { ProfilingRun } from '@/lib/api/adminMeasurements';

/** When the run started producing (its row is created by the first delivered sample), and where. */
export function runLabel(run: Pick<ProfilingRun, 'created_at' | 'target'>): string {
  const host = run.target?.host;
  return `${clockTime(run.created_at)} · ${host ? host : 'all servers'}`;
}
