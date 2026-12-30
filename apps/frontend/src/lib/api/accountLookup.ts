import type { AccountEntry } from './accounts';
import { getJson, withQuery } from './request';

const LOOKUP = '/v1/admin/accounts/lookup';

/** The accounts behind ids; ids with no account are left out. */
export async function lookupAccounts(ids: string[]): Promise<{ accounts: AccountEntry[] }> {
  return getJson(withQuery(LOOKUP, { id: ids }));
}

/** The newest accounts that the search on the Users page finds for `words`, `limit` at most. */
export async function findAccounts(
  words: string,
  limit: number,
  signal?: AbortSignal,
): Promise<{ accounts: AccountEntry[] }> {
  return getJson(withQuery(LOOKUP, { q: words, limit }), signal);
}
