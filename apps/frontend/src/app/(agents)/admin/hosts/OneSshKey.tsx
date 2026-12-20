import type { ComputeCatalog, ComputeConnection } from '@/lib/api/compute';

import { SSH_KEY_SECTION } from './ComputeCredentials';

/** The one saved SSH key every machine signs in with, as the catalog names it. */
export function oneSshKey(
  catalog: ComputeCatalog,
  connections: ComputeConnection[],
): ComputeConnection | undefined {
  return connections.find(
    (connection) =>
      connection.provider_id === 'existing_ssh' && connection.id === catalog.ssh_connection_id,
  );
}

/** Why the one key cannot sign in to a new server yet, if it cannot. */
export function oneSshKeyBlocker(key: ComputeConnection | undefined): string | null {
  if (!key) return 'Choose the SSH key every server signs in with, under SSH key above.';
  if (key.status !== 'verified') return `Check the SSH key ${key.name} under Accounts & SSH keys.`;
  return null;
}

/** The one key, shown where a form once asked for a key; changed only under SSH key. */
export function OneSshKeyNote({
  sshKey,
  who,
}: {
  sshKey: ComputeConnection | undefined;
  who: string;
}) {
  return (
    <div className="space-y-1 text-sm">
      <p className="font-medium">SSH key</p>
      <p className="text-gray-600 dark:text-gray-300">
        {sshKey ? (
          <>
            {who} sign in with{' '}
            <span className="font-medium text-gray-900 dark:text-gray-50">{sshKey.name}</span>, as
            every server does.
          </>
        ) : (
          'No SSH key is chosen yet.'
        )}{' '}
        <a className="underline underline-offset-2" href={`#${SSH_KEY_SECTION}`}>
          Change it under SSH key
        </a>
      </p>
    </div>
  );
}
