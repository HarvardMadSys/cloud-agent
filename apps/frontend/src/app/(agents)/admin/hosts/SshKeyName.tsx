import type { ComputeConnection } from '@/lib/api/compute';
import { LiveText } from '@/lib/liveClock';

import { AuditActor } from '../audit/AuditActor';
import { ago, Time } from '../shared';

const muted = 'text-muted';

/** When the key was saved and who saved it, as far as the control plane recorded either. */
function Added({ sshKey }: { sshKey: ComputeConnection }) {
  const when = sshKey.created_at;
  const who = sshKey.added_by;
  if (!when && !who) return null;
  return (
    <p className={`text-xs ${muted}`}>
      Added
      {when && (
        <>
          {' '}
          <Time value={when}>
            <LiveText read={() => ago(when)} />
          </Time>
        </>
      )}
      {who && (
        <>
          {' '}
          by <AuditActor actor={who} currentUserId={null} />
        </>
      )}
    </p>
  );
}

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
  /** Off under a heading that is its name. */
  named?: boolean;
  className?: string;
}) {
  const fingerprint = sshKey.public_key_fingerprint;
  return (
    <div className={`min-w-0 space-y-0.5 ${className}`}>
      {named && <p className="break-words text-sm font-medium text-foreground">{sshKey.name}</p>}
      {fingerprint ? (
        <p className={`break-all font-mono text-xs ${muted}`}>{fingerprint}</p>
      ) : (
        <p className="text-xs text-secondary">
          No fingerprint yet: Check reads it from the private key.
        </p>
      )}
      <Added sshKey={sshKey} />
    </div>
  );
}
