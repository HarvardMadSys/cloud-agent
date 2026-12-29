import { type AdminRunFilters } from '@/lib/api/adminRuns';
import { type AdminUsageFilters } from '@/lib/api/adminUsage';

/**
 * What tells one selection from another: of a window that ends now, how many days long it is or the
 * day it starts on, with the hours of it that are read, and of any other, its ends.
 */
export function selectionKey(
  days: number | string | null,
  filters: AdminUsageFilters | AdminRunFilters,
  ...rest: unknown[]
): unknown[] {
  return [days, days === null ? filters : { ...filters, since: null, until: null }, ...rest];
}
