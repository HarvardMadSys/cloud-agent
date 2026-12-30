import { listAdminAuditLog, type AdminAuditLogEntry } from '@/lib/api/admin';

import { adminKept } from '../adminKept';

/** What the audit log calls taking a server out of use. */
const ACTIONS = ['agent.compute.allocation.retire', 'agent.runner_host.remove'];

/** Who took servers out of use, and when, newest first. The latest hundred of each kind. */
export const serverRemovals = adminKept(
  'server-removals',
  async (signal): Promise<AdminAuditLogEntry[]> => {
    const pages = await Promise.all(
      ACTIONS.map((action) => listAdminAuditLog({ action, actors: 'all', limit: 100 }, signal)),
    );
    return pages.flatMap(({ entries }) => entries).sort((a, b) => b.id - a.id);
  },
);
