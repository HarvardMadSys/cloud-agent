import type { ComputeConnection } from '@/lib/api/compute';

import { describeActor } from '../audit/describe';
import { ago, dateTime } from '../shared';

const muted = 'text-gray-500 dark:text-gray-400';

/** When the key was saved and who saved it, as far as the control plane recorded either. */
function Added({ sshKey }: { sshKey: ComputeConnection }) {
  const when = sshKey.created_at;
  const who = sshKey.added_by ? describeActor(sshKey.added_by, null) : null;
  if (!when && !who) return null;
  return (
    <p className={`text-xs ${muted}`}>
      Added
      {when && (
        <>
          {' '}
          <time dateTime={when} title={dateTime(when)}>
            {ago(when)}
          </time>
        </>
      )}
      {who && (
        <>
          {' '}
          by <span title={who.title}>{who.label}</span>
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
  className = '',
}: {
  sshKey: ComputeConnection;
  className?: string;
}) {
  const fingerprint = sshKey.public_key_fingerprint;
  return (
    <div className={`min-w-0 space-y-0.5 ${className}`}>
      <p className="break-words text-sm font-medium text-gray-900 dark:text-gray-50">
        {sshKey.name}
      </p>
      {fingerprint ? (
        <p className={`break-all font-mono text-xs ${muted}`}>{fingerprint}</p>
      ) : (
        <p className={`text-xs ${muted}`}>
          No fingerprint yet: Check reads it from the private key.
        </p>
      )}
      <Added sshKey={sshKey} />
    </div>
  );
}
