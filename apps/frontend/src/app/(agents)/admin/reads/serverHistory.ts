import { listAdminAuditLog, type AdminAuditLogEntry } from '@/lib/api/admin';

import { adminKept } from '../adminKept';

/** What the audit log has rows about, such as a host. */
export interface HistoryTarget {
  type: string;
  id: string;
}

export interface ServerHistoryPage {
  entries: AdminAuditLogEntry[];
  /** The rows below it are still to be read. */
  next_cursor: number | null;
}

/**
 * The rows about any of `targets`, newest first. The log answers for one target at a time, so
 * their pages are put together here.
 */
export async function readServerHistory(
  targets: readonly HistoryTarget[],
  before: number | null,
  signal: AbortSignal,
): Promise<ServerHistoryPage> {
  const pages = await Promise.all(
    targets.map((target) => listAdminAuditLog({ target, actors: 'all', before }, signal)),
  );
  // Below the row where one target's page ends, its next rows are still to come, and another's
  // would be listed without them.
  const ends = pages.flatMap(({ next_before }) => (next_before === null ? [] : [next_before]));
  const end = ends.length > 0 ? Math.max(...ends) : null;
  const entries = pages
    .flatMap((page) => page.entries)
    .filter(({ id }) => end === null || id >= end)
    .sort((a, b) => b.id - a.id);
  return { entries, next_cursor: end };
}

/** The newest of them. */
export const serverHistory = adminKept(
  'server-history',
  (signal, targets: readonly HistoryTarget[]) => readServerHistory(targets, null, signal),
);
