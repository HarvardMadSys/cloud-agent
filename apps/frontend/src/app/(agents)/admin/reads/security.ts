import { listAdminAuditLog } from '@/lib/api/admin';
import { listAccounts, type AccountEntry } from '@/lib/api/accounts';
import { listAdminTokens } from '@/lib/api/adminTokens';

import { rememberAccounts } from '../accountNames';
import { adminKept } from '../adminKept';

/** Every administrator, closed and suspended accounts included. */
export const administrators = adminKept('administrators', async (signal) => {
  const found: AccountEntry[] = [];
  let offset = 0;
  for (;;) {
    const { accounts, total } = await listAccounts('', offset, signal, { admin: true });
    const listed = accounts.filter((account) => account.is_admin);
    found.push(...listed);
    offset += accounts.length;
    // A server from before the filter answers with every account.
    if (listed.length < accounts.length || accounts.length === 0 || offset >= total) break;
  }
  rememberAccounts(found);
  return found;
});

/** When an account was last made an administrator, by its id. */
export const adminGrants = adminKept('admin-grants', async (signal) => {
  const latest: Record<string, string> = {};
  for (const action of ['setup_admin', 'grant_admin']) {
    const { entries } = await listAdminAuditLog(
      { action: `agent.local_account.${action}`, actors: 'all', limit: 100 },
      signal,
    );
    // The newest come first.
    for (const { target_id: id, created_at: at, success } of [...entries].reverse()) {
      if (success) latest[id] = at;
    }
  }
  return latest;
});

export const adminTokens = adminKept('tokens', (signal) => listAdminTokens(signal));
