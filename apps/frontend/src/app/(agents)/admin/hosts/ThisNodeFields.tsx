'use client';

import { Disclosure } from '@/components/ui/Disclosure';
import { FormField } from '@/components/ui/FormField';
import type { ComputeConnection, ComputeProvider } from '@/lib/api/compute';
import { SECTION_HEADING } from '@/components/ui/Section';

import { FORM_ROW, inputClass, TEXT_LINK, WARNING_TEXT } from './compute-ui';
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
    <fieldset className="min-w-0">
      <legend className={`float-left w-full border-b border-border pb-2 ${SECTION_HEADING}`}>
        This node
      </legend>
      <div className="clear-both" />
      {/* Nothing is said while the deployment's address is still being read,
          or after the administrator clears it: the field itself asks then. */}
      {(address || addressMissing) && (
        <p className={`${FORM_ROW} text-sm leading-6 text-secondary`}>
          {address ? (
            <>
              Setup signs in to{' '}
              <span className="font-medium text-foreground">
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
      <FormField layout="setting" label="SSH username">
        <input
          className={inputClass}
          required
          value={control.username}
          onChange={(event) => onChange({ ...control, username: event.target.value })}
        />
      </FormField>
      <div className={`${FORM_ROW} space-y-1 text-sm`}>
        <span className="block font-medium text-foreground">SSH key</span>
        {sshKey ? (
          <SshKeyName sshKey={sshKey} className="py-1" />
        ) : (
          <p className="text-foreground">
            {keyName ?? (addingKey ? 'A new key, added below' : 'None chosen yet')}
          </p>
        )}
        <p className="text-xs leading-5 text-secondary">
          Every server signs in with this key.{' '}
          <a className={TEXT_LINK} href={`#${SSH_KEY_SECTION}`}>
            Change it under SSH key
          </a>
        </p>
      </div>
      {addingKey && sshProvider && (
        <CredentialFields
          provider={sshProvider}
          value={newKey}
          onChange={onNewKeyChange}
          suggestedName={NEW_KEY_NAME}
        />
      )}
      {keyWarning && <p className={`${FORM_ROW} ${WARNING_TEXT}`}>{keyWarning}</p>}
      <Disclosure
        open={addressMissing}
        className={FORM_ROW}
        summary="Different SSH address or port"
        summaryClassName="text-sm text-foreground"
      >
        <p className="mt-2 text-xs leading-5 text-secondary">
          For when servers reach this node by another name than the deployment gave.
        </p>
        <div className="mt-1">
          <FormField layout="setting" label="SSH address">
            <input
              className={inputClass}
              required
              value={control.address}
              onChange={(event) => onChange({ ...control, address: event.target.value })}
            />
          </FormField>
          <FormField layout="setting" label="SSH port">
            <input
              className={inputClass}
              type="number"
              min={1}
              max={65535}
              required
              value={control.port}
              onChange={(event) => onChange({ ...control, port: event.target.value })}
            />
          </FormField>
        </div>
      </Disclosure>
    </fieldset>
  );
}
