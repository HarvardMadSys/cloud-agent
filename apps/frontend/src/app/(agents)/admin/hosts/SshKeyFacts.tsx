'use client';

import { useState } from 'react';

import type { ComputeConnection, ComputeHostKey } from '@/lib/api/compute';

import { buttonClass } from './compute-ui';

/** Key types as `ssh-keygen -l` names them. */
const KEY_TYPES: Record<string, string> = {
  'ssh-ed25519': 'ED25519',
  'ecdsa-sha2-nistp256': 'ECDSA',
  'ecdsa-sha2-nistp384': 'ECDSA',
  'ecdsa-sha2-nistp521': 'ECDSA',
  'ssh-rsa': 'RSA',
};

const MARKERS: Record<string, string> = {
  '@cert-authority': 'certificate authority',
  '@revoked': 'revoked',
};

const muted = 'text-gray-500 dark:text-gray-400';
const fingerprintClass = 'break-all font-mono text-xs';

/** The host names a known_hosts line lists, readable: a hashed one names nothing. */
function hostsLabel(hosts: string[]): string {
  return hosts.map((host) => (host.startsWith('|1|') ? 'a hashed host name' : host)).join(', ');
}

/**
 * Whether the host keys saved on an SSH key cover this machine, as OpenSSH
 * looks one up: `address` on port 22, `[address]:port` on any other. Only plain
 * names are compared; a hashed or wildcard pattern, or a certificate authority,
 * may cover it, so the answer is then `unknown`.
 *
 * Setup runs OpenSSH with `CheckHostIP` at its default, off, so it looks the
 * machine up only by the name it was given, lowercased: a host key saved under
 * the machine's IP address does not cover its host name, nor the reverse.
 */
export function coversHost(
  keys: ComputeHostKey[],
  address: string,
  port: number,
): 'yes' | 'no' | 'unknown' {
  const target = (port === 22 ? address : `[${address}]:${port}`).trim().toLowerCase();
  let unknown = false;
  for (const key of keys) {
    if (key.marker === '@revoked') continue;
    for (const host of key.hosts) {
      if (key.marker || host.startsWith('|') || /[*?!]/.test(host)) unknown = true;
      else if (host.toLowerCase() === target) return 'yes';
    }
  }
  return unknown ? 'unknown' : 'no';
}

/** An SSH key's public half, to install where the key signs in. */
function PublicKey({ name, value }: { name: string; value: string }) {
  const [copied, setCopied] = useState<boolean | 'failed'>(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // No clipboard on a page served over plain HTTP, or the browser refused.
      setCopied('failed');
    }
  };
  return (
    <div className="min-w-0">
      <div className="flex min-w-0 items-start gap-2">
        <code
          aria-label={`Public key of ${name}`}
          className="min-w-0 flex-1 select-all break-all rounded-lg bg-gray-50 px-3 py-2 font-mono text-xs dark:bg-white/5"
        >
          {value}
        </code>
        <button
          type="button"
          className={buttonClass}
          aria-label={`Copy the public key of ${name}`}
          onClick={() => void copy()}
        >
          {copied === true ? 'Copied' : 'Copy'}
        </button>
      </div>
      {copied === 'failed' && (
        <p role="alert" className="mt-1 text-xs text-red-600 dark:text-red-400">
          Could not copy. Select the key and copy it.
        </p>
      )}
    </div>
  );
}

/** The verified host keys saved on an SSH key, one line per known_hosts entry. */
/** Saved host-key lines OpenSSH skips, such as a pasted key with a stray character. */
function Unreadable({ count, none }: { count: number; none: boolean }) {
  const them = count === 1 ? 'it' : 'them';
  return (
    <p className="text-amber-700 dark:text-amber-300">
      {count === 1 ? 'One saved line' : `${count} saved lines`} can&apos;t be read, so OpenSSH skips{' '}
      {them}
      {none ? ' and this key covers no machine yet' : ''}. Replace {them} with Edit.
    </p>
  );
}

function HostKeys({ keys, unreadable }: { keys: ComputeHostKey[]; unreadable: number }) {
  if (!keys.length) {
    if (unreadable) return <Unreadable count={unreadable} none />;
    return (
      <p className={muted}>
        None. Only a new CloudLab or Chameleon server, which registers its own host key at first
        boot, can use this key. To use it for Server setup or a machine you already have, add that
        machine&apos;s host keys with Edit.
      </p>
    );
  }
  // Plain lines rather than a list: each row of the SSH keys list holds these.
  return (
    <div className="space-y-1">
      {keys.map((key, index) => (
        <p key={`${index}:${key.fingerprint}`} className="min-w-0">
          <span className="break-all">{hostsLabel(key.hosts)}</span>
          <span className={muted}>
            {' '}
            · {KEY_TYPES[key.type] ?? key.type}
            {key.marker ? ` · ${MARKERS[key.marker] ?? key.marker}` : ''}
          </span>{' '}
          <span className={`${fingerprintClass} ${muted}`}>{key.fingerprint}</span>
        </p>
      ))}
      {unreadable > 0 && <Unreadable count={unreadable} none={false} />}
    </div>
  );
}

/**
 * What an SSH key row says about the key: the public half a machine must hold
 * for the key to sign in, and the verified host keys of the machines it may
 * sign in to.
 */
export default function SshKeyFacts({ connection }: { connection: ComputeConnection }) {
  const publicKey = connection.configuration.public_key;
  return (
    <dl className="space-y-3 text-sm">
      <div className="space-y-1">
        <dt className="font-medium">Public key</dt>
        <dd className="space-y-1">
          {typeof publicKey === 'string' ? (
            <>
              {connection.public_key_fingerprint && (
                <p className={`${fingerprintClass} ${muted}`}>
                  {connection.public_key_fingerprint}
                </p>
              )}
              <PublicKey name={connection.name} value={publicKey} />
            </>
          ) : (
            <p className={muted}>Not shown yet: Check reads it from the private key.</p>
          )}
        </dd>
      </div>
      <div className="space-y-1">
        <dt className="font-medium">Verified host keys</dt>
        <dd>
          <HostKeys
            keys={connection.host_keys ?? []}
            unreadable={connection.unreadable_host_keys ?? 0}
          />
        </dd>
      </div>
    </dl>
  );
}
