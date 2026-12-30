import { listAdminAuditLog } from '@/lib/api/admin';
import { listAccounts, listListedAdministrators, type AccountEntry } from '@/lib/api/accounts';
import { listAdminTokens } from '@/lib/api/adminTokens';

import { rememberAccounts } from '../accountNames';
import { adminKept } from '../adminKept';
import { orNone } from './orNone';

export interface Administrators {
  /** Every administrator, closed and suspended accounts included. */
  accounts: AccountEntry[];
  /** Those the setting names that are no administrators yet. */
  waiting: AccountEntry[];
  /** How many addresses of the setting no account has. */
  withoutAccount: number;
}

/**
 * `outdated` while a deployment has not replaced the control plane yet: the one before knows no
 * filter and answers with accounts of every kind, so what is missing from its answer is unknown.
 */
export const administrators = adminKept(
  'administrators',
  async (signal): Promise<Administrators | 'outdated'> => {
    const found: AccountEntry[] = [];
    let offset = 0;
    for (;;) {
      const { accounts, total } = await listAccounts('', offset, signal, { admin: true });
      if (accounts.some((entry) => !entry.is_admin || entry.admin_by_setting === undefined))
        return 'outdated';
      found.push(...accounts);
      offset += accounts.length;
      if (accounts.length === 0 || offset >= total) break;
    }
    const listed = await orNone(listListedAdministrators(signal), null);
    if (!listed) return 'outdated';
    rememberAccounts([...found, ...listed.accounts]);
    return {
      accounts: found,
      waiting: listed.accounts,
      withoutAccount: listed.without_account,
    };
  },
);

export interface Grants {
  /** When each account was last made an administrator, by its id. */
  at: Record<string, string>;
  /** Any grant that is not in `at` is older than this. Null where every record was read. */
  before: string | null;
}

export const adminGrants = adminKept('admin-grants', async (signal): Promise<Grants> => {
  const at: Record<string, string> = {};
  let before: string | null = null;
  const later = (one: string | null | undefined, two: string) =>
    one && Date.parse(one) > Date.parse(two) ? one : two;
  for (const action of ['setup_admin', 'grant_admin']) {
    const { entries, next_before: older } = await listAdminAuditLog(
      { action: `agent.local_account.${action}`, actors: 'all', limit: 100 },
      signal,
    );
    for (const { target_id: id, created_at: time, success } of entries) {
      if (success) at[id] = later(at[id], time);
    }
    // The newest come first.
    const oldest = entries.at(-1);
    if (older !== null && oldest) before = later(before, oldest.created_at);
  }
  return { at, before };
});

export const adminTokens = adminKept('tokens', (signal) => listAdminTokens(signal));
