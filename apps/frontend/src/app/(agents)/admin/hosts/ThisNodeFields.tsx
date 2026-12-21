'use client';

import type { ComputeConnection, ComputeProvider } from '@/lib/api/compute';

import { inputClass } from './compute-ui';
import { CredentialFields, initialCredential, SSH_KEY_SECTION } from './ComputeCredentials';
import SshKeyName from './SshKeyName';

/** The name a key added in Server setup is saved under. */
export const NEW_KEY_NAME = 'Control-plane key';

type ControlMachine = { connection_id: string; address: string; port: string; username: string };

/**
 * The SSH sign-in to this node, the one that serves this site and runs its
 * control plane: servers connect to it, so its address comes from the
 * deployment and is asked for only to override it, or when it gave none.
 */
export default function ThisNodeFields({
  control,
  onChange,
  sshKey,
  keyName,
  addingKey,
  keyWarning,
  sshProvider,
  newKey,
  onNewKeyChange,
  addressMissing,
}: {
  control: ControlMachine;
  onChange: (control: ControlMachine) => void;
  /** The saved SSH key setup signs in with, if it is among the saved keys. */
  sshKey: ComputeConnection | undefined;
  /** What names the key when it is not among them. */
  keyName: string | null;
  /** None is named: the form adds one, which becomes it. */
  addingKey: boolean;
  keyWarning: string | null;
  sshProvider?: ComputeProvider;
  newKey: ReturnType<typeof initialCredential>;
  onNewKeyChange: (value: ReturnType<typeof initialCredential>) => void;
  addressMissing: boolean;
}) {
  const address = control.address.trim();
  return (
    <fieldset className="space-y-3">
      <legend className="mb-2 text-sm font-semibold">This node</legend>
      {/* Nothing is said while the deployment's address is still being read,
          or after the administrator clears it: the field itself asks then. */}
      {(address || addressMissing) && (
        <p className="text-sm text-gray-600 dark:text-gray-300">
          {address ? (
            <>
              Setup signs in to{' '}
              <span className="font-medium text-gray-900 dark:text-gray-50">
                {address}
                {control.port !== '22' && control.port ? ` port ${control.port}` : ''}
              </span>{' '}
              over SSH, and servers reach it at that address.
            </>
          ) : (
            'This deployment does not name an SSH address for this node: enter it below.'
          )}
        </p>
      )}
      <div className="grid gap-4 sm:grid-cols-2">
        <label className="block text-sm">
          <span className="mb-1 block font-medium">SSH username</span>
          <input
            className={inputClass}
            required
            value={control.username}
            onChange={(event) => onChange({ ...control, username: event.target.value })}
          />
        </label>
        <div className="block text-sm">
          <span className="mb-1 block font-medium">SSH key</span>
          {sshKey ? (
            <SshKeyName sshKey={sshKey} className="py-1" />
          ) : (
            <p className="flex min-h-11 items-center">
              {keyName ?? (addingKey ? 'A new key, added below' : 'None chosen yet')}
            </p>
          )}
          <p className="text-xs text-gray-500 dark:text-gray-400">
            Every server signs in with this key.{' '}
            <a className="underline underline-offset-2" href={`#${SSH_KEY_SECTION}`}>
              Change it under SSH key
            </a>
          </p>
        </div>
      </div>
      {addingKey && sshProvider && (
        <CredentialFields
          provider={sshProvider}
          value={newKey}
          onChange={onNewKeyChange}
          suggestedName={NEW_KEY_NAME}
        />
      )}
      {keyWarning && <p className="text-sm text-amber-700 dark:text-amber-300">{keyWarning}</p>}
      <details open={addressMissing}>
        <summary className="cursor-pointer text-sm">Different SSH address or port</summary>
        <p className="mt-3 text-sm text-gray-600 dark:text-gray-300">
          For when servers reach this node by another name than the deployment gave.
        </p>
        <div className="mt-3 grid gap-4 sm:grid-cols-2">
          <label className="block text-sm">
            <span className="mb-1 block font-medium">SSH address</span>
            <input
              className={inputClass}
              required
              value={control.address}
              onChange={(event) => onChange({ ...control, address: event.target.value })}
            />
          </label>
          <label className="block text-sm">
            <span className="mb-1 block font-medium">SSH port</span>
            <input
              className={inputClass}
              type="number"
              min={1}
              max={65535}
              required
              value={control.port}
              onChange={(event) => onChange({ ...control, port: event.target.value })}
            />
          </label>
        </div>
      </details>
    </fieldset>
  );
}
