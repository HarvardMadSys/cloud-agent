import { listAdminAuditLog } from '@/lib/api/admin';
import { getAdminOverview, getSecurityChecks } from '@/lib/api/adminOverview';

import { adminKept } from '../adminKept';

export const overviewSummary = adminKept('overview', (signal) => getAdminOverview(signal));
export const securityChecks = adminKept('security', (signal) => getSecurityChecks(signal));

/** How many records the audit log has lost: every answer of it says so. */
export const auditLosses = adminKept('audit-losses', async (signal) => {
  const { write_failures } = await listAdminAuditLog({ limit: 1 }, signal);
  return { write_failures };
});
