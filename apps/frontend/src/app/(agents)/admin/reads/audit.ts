import { listAdminAuditLog } from '@/lib/api/admin';

import { namesRead } from '../accountNames';
import { adminKept } from '../adminKept';
import { auditFiltersFromQuery, auditQuery } from '../audit/filters';

/** The newest rows. `query` is the Audit log's (`queryFromAuditFilters`). */
export const auditLog = adminKept('audit', async (signal, query: string) => {
  const filters = auditQuery(auditFiltersFromQuery(query));
  const page = await listAdminAuditLog({ ...filters, before: null }, signal);
  // A period such as the last 24 hours is counted from this read, for the pages after it as well.
  const { since } = filters;
  return { ...page, since, next_cursor: page.next_before, read_at: Date.now() };
});

/** One entry, which a link opens before the list has come to it. Null where the log has none. */
export const auditEntry = adminKept('audit-entry', async (signal, id: number) => {
  const { entries } = await listAdminAuditLog({ actors: 'all', before: id + 1, limit: 1 }, signal);
  const entry = entries.find((one) => one.id === id) ?? null;
  await namesRead([entry?.actor_account_id, entry?.target_user_id]);
  return { entry };
});
