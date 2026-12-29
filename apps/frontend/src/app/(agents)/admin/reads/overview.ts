import { listAdminAuditLog } from '@/lib/api/admin';
import { getAdminOverview, getSecurityChecks } from '@/lib/api/adminOverview';

import { adminKept } from '../adminKept';

export const overviewSummary = adminKept('overview', (signal) => getAdminOverview(signal));
export const securityChecks = adminKept('security', (signal) => getSecurityChecks(signal));

export const RECENT_CHANGES = 5;

/** The newest changes, however much was only looked at since, and how many records were lost. */
export const recentChanges = adminKept('changes', (signal) =>
  listAdminAuditLog({ kind: 'change', limit: RECENT_CHANGES }, signal),
);
