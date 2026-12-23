import { type AdminRunFilters } from '@/lib/api/adminRuns';
import { type AdminUsageFilters } from '@/lib/api/adminUsage';

/**
 * What tells one selection from another: of a window that is so many days long and ends now, its
 * length, and of any other, its ends.
 */
export function selectionKey(
  days: number | null,
  filters: AdminUsageFilters | AdminRunFilters,
  ...rest: unknown[]
): unknown[] {
  return [days, days === null ? filters : { ...filters, since: null, until: null }, ...rest];
}
