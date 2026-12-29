import { getAdminUsage, type AdminUsageFilters } from '@/lib/api/adminUsage';

import { adminKept } from '../adminKept';
import { selectionKey } from './selectionKey';

/**
 * The usage of a window. `days` is its length, or its first day, where it ends now, and null for
 * one with its own ends. The answer names the filters it is of: one kept from before has the ends
 * it was read with.
 */
export const usage = adminKept(
  'usage',
  async (
    signal,
    _days: number | string | null,
    filters: AdminUsageFilters,
    _window: 'shown' | 'before',
  ) => ({
    filters,
    usage: await getAdminUsage(filters, signal),
    /** When it was read, in milliseconds. */
    read_at: Date.now(),
  }),
  selectionKey,
);
