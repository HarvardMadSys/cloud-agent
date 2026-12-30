import type { ComputeConnection } from '@/lib/api/compute';

import { ConnectionAdded } from './ConnectionAdded';
import { keyType } from './keyType';

/**
 * A saved SSH key, the same wherever the console names one: its name, the
 * fingerprint of its public half as `ssh-keygen -l` prints it, which tells
 * keys with the same name apart, and when it was added and by whom. Who added
 * it comes from the audit trail. Nothing records when a key last signed in, so
 * that is not shown.
 */
export default function SshKeyName({
  sshKey,
  named = true,
  className = '',
}: {
  sshKey: ComputeConnection;
  /** Off in the drawer that is headed with its name, which says the key's type too. */
  named?: boolean;
  className?: string;
}) {
  const fingerprint = sshKey.public_key_fingerprint;
  const { public_key: half } = sshKey.configuration;
  const type = !named && typeof half === 'string' ? keyType(half.split(' ')[0]) : null;
  return (
    <div className={`min-w-0 space-y-0.5 ${className}`}>
      {named && <p className="break-words text-sm font-medium text-foreground">{sshKey.name}</p>}
      {fingerprint ? (
        <p className="break-all font-mono text-xs text-muted">
          {type && <span className="font-sans">{type} </span>}
          {fingerprint}
        </p>
      ) : (
        <p className="text-xs text-secondary">
          No fingerprint yet: Check reads it from the private key.
        </p>
      )}
      <ConnectionAdded connection={sshKey} />
    </div>
  );
}
