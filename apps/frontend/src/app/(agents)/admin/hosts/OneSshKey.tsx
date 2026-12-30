import Link from 'next/link';

import type { ComputeCatalog, ComputeConnection } from '@/lib/api/compute';

import { CREDENTIALS_SETUP, SSH_KEY_SECTION } from './ComputeCredentials';
import { FORM_ROW, TEXT_LINK } from './compute-ui';
import SshKeyName from './SshKeyName';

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
  if (!key) return 'Choose the SSH key new servers sign in with, in Settings → Servers.';
  if (key.status !== 'verified') return `Check ${key.name} in Settings → Servers, under SSH keys.`;
  return null;
}

/** The one key, shown where a form once asked for a key; changed only in Settings → Servers. */
export function OneSshKeyNote({ sshKey }: { sshKey: ComputeConnection | undefined }) {
  return (
    <div className={`${FORM_ROW} space-y-1 text-sm`}>
      <p className="font-medium text-foreground">SSH key</p>
      {sshKey && <SshKeyName sshKey={sshKey} />}
      <p className="text-xs leading-5 text-secondary">
        {!sshKey && 'No SSH key is chosen yet. '}
        <Link className={TEXT_LINK} href={`${CREDENTIALS_SETUP}#${SSH_KEY_SECTION}`}>
          Change it in Settings → Servers
        </Link>
      </p>
    </div>
  );
}
