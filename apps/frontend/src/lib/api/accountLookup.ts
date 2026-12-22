import type { AccountEntry } from './accounts';
import { getJson, withQuery } from './request';

/** The accounts behind ids; ids with no account are left out. */
export async function lookupAccounts(ids: string[]): Promise<{ accounts: AccountEntry[] }> {
  return getJson(withQuery('/v1/admin/accounts/lookup', { id: ids }));
}
