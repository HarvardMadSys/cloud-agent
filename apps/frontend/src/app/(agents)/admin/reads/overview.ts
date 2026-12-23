import {
  getAdminOverview,
  getAdminOverviewTopUsers,
  getSecurityChecks,
} from '@/lib/api/adminOverview';

import { adminKept } from '../adminKept';

export const overviewSummary = adminKept('overview', (signal) => getAdminOverview(signal));
export const overviewTopUsers = adminKept('top-users', (signal) =>
  getAdminOverviewTopUsers(signal),
);
export const securityChecks = adminKept('security', (signal) => getSecurityChecks(signal));
