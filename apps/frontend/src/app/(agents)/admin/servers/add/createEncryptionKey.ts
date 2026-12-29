import { setAgentAdminSettings } from '@/lib/api/adminSettings';
import { appQueryClient } from '@/lib/query/appQueryClient';

import { readAdminSettings, saveAdminSettings } from '../../adminReads';

/**
 * Makes the key that encrypts the credentials of accounts, SSH keys and setups, and saves it. The
 * control plane refuses to replace one that is there.
 */
export async function createEncryptionKey(account: string | undefined): Promise<void> {
  // Leaving the page does not stop it halfway.
  const { signal } = new AbortController();
  const { revision } = await readAdminSettings(appQueryClient, account, signal);
  const key = Array.from(crypto.getRandomValues(new Uint8Array(32)), (byte) =>
    byte.toString(16).padStart(2, '0'),
  ).join('');
  await saveAdminSettings(appQueryClient, account, signal, () =>
    setAgentAdminSettings({ compute_encryption_key: key }, revision, signal),
  );
}
