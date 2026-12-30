import { saveConfiguration } from '@/lib/api/adminConfiguration';
import { appQueryClient } from '@/lib/query/appQueryClient';

import { readAdminSettings, settingsChanged, settingsChangeFailed } from '../../adminReads';

/**
 * Makes the key that encrypts the credentials of accounts, SSH keys and setups, and saves it. The
 * control plane refuses to replace one that is there.
 */
export async function createEncryptionKey(account: string | undefined): Promise<void> {
  // Leaving the page does not stop it halfway.
  const { signal } = new AbortController();
  const { documents } = await readAdminSettings(appQueryClient, account, signal);
  const key = Array.from(crypto.getRandomValues(new Uint8Array(32)), (byte) =>
    byte.toString(16).padStart(2, '0'),
  ).join('');
  try {
    await saveConfiguration({
      documents: [
        {
          document: 'application',
          reviewed_revision: documents.application?.revision ?? 0,
          changes: { compute_encryption_key: key },
        },
      ],
    });
  } catch (cause) {
    settingsChangeFailed(account, cause);
    throw cause;
  }
  settingsChanged(account);
}
