import { listAdminAuditLog } from '@/lib/api/admin';

import { adminKept } from '../adminKept';
import { auditFiltersFromQuery, auditQuery } from '../audit/filters';

/** The newest rows. `query` is the Audit log's (`queryFromAuditFilters`). */
export const auditLog = adminKept('audit', async (signal, query: string) => {
  const filters = auditQuery(auditFiltersFromQuery(query));
  const page = await listAdminAuditLog({ ...filters, before: null }, signal);
  return { ...page, next_cursor: page.next_before, read_at: Date.now() };
});

/** One entry, which a link opens before the list has come to it. Null where the log has none. */
export const auditEntry = adminKept('audit-entry', async (signal, id: number) => {
  const { entries } = await listAdminAuditLog({ actors: 'all', before: id + 1, limit: 1 }, signal);
  return { entry: entries.find((entry) => entry.id === id) ?? null };
});
