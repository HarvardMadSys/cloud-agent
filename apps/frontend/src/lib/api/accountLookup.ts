import { agentApiBase } from '@/config/env';
import type { AccountEntry } from './accounts';
import { fetchWithAuth, jsonOrThrow } from './client';

/** The accounts behind ids that other admin pages show; ids with no account are left out. */
export async function lookupAccounts(
  ids: string[],
  signal?: AbortSignal,
): Promise<{ accounts: AccountEntry[] }> {
  const query = new URLSearchParams();
  for (const id of ids) query.append('id', id);
  return jsonOrThrow(
    await fetchWithAuth(agentApiBase, `/v1/admin/accounts/lookup?${query}`, {
      cache: 'no-store',
      signal,
    }),
  );
}
