import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';

import { FormField } from '@/components/ui/FormField';
import { Select } from '@/components/ui/Select';
import {
  saveComputeConnection,
  type ComputeConnection,
  type ComputeProvider,
} from '@/lib/api/compute';
import { EmptyState } from '@/components/ui/EmptyState';
import { SECTION_HEADING } from '@/components/ui/Section';

import { Notice } from '../console';
import {
  initialFields,
  inputClass,
  parseFields,
  ProviderFields,
  TEXT_LINK,
  WARNING_TEXT,
} from './compute-ui';

export const NEW_CREDENTIAL = '__new__';

export interface CredentialDraft {
  selection: string;
  name: string;
  values: Record<string, string>;
  secret: string;
}

export function credentialLabel(providerId: string, providerName?: string): string {
  return providerId === 'existing_ssh' ? 'SSH key' : `${providerName ?? providerId} account`;
}

export function initialCredential(
  provider: ComputeProvider | undefined,
  connections: ComputeConnection[],
): CredentialDraft {
  const saved = connections.filter((item) => item.provider_id === provider?.id);
  return {
    selection: saved.length === 1 ? saved[0].id : '',
    name: '',
    values: initialFields(provider?.connection_fields ?? []),
    secret: '',
  };
}

/** Where every account and SSH key is added, checked and edited. */
export const CREDENTIALS_SETUP = '/admin/settings?tab=compute';
/** The Compute tab's sections, as its links and Settings search name them. */
export const SETUP_SECTION = 'compute-setting-setup';
export const ACCOUNTS_SECTION = 'compute-setting-accounts';
/** The one SSH key every server and Server setup's machine sign in with. */
export const SSH_KEY_SECTION = 'compute-setting-ssh-key';
/** A provider's saved defaults in the Compute tab, such as CloudLab's. */
export function providerSettingsSection(providerId: string): string {
  return `compute-setting-${providerId}`;
}

/** Settings' Compute tab, opening its form to add an account or key of this provider. */
function credentialSetupHref(providerId: string): string {
  return `${CREDENTIALS_SETUP}&add=${encodeURIComponent(providerId)}#${ACCOUNTS_SECTION}`;
}

/**
 * The saved account or key a choice names. One saved is the choice until
 * another is made, also when it was saved after the form opened.
 */
export function credentialChoice(selection: string, saved: ComputeConnection[]): string {
  if (saved.some((item) => item.id === selection)) return selection;
  return saved.length === 1 ? saved[0].id : '';
}

/** Whether a saved SSH key holds verified host keys. */
function hasHostKeys(connection: ComputeConnection | undefined): boolean {
  const known = connection?.configuration.known_hosts;
  return typeof known === 'string' && known.trim() !== '';
}

/** Save the account or SSH key a draft adds. The service keeps it unverified. */
export async function saveNewCredential(
  provider: ComputeProvider,
  draft: CredentialDraft,
  defaultName: string,
): Promise<ComputeConnection> {
  const { connection } = await saveComputeConnection({
    name: draft.name.trim() || defaultName,
    provider_id: provider.id,
    configuration: parseFields(provider.connection_fields, draft.values),
    secret: draft.secret,
  });
  return connection;
}

export function CredentialFields({
  provider,
  value,
  onChange,
  editing = false,
  suggestedName,
}: {
  provider: ComputeProvider;
  value: CredentialDraft;
  onChange: (value: CredentialDraft) => void;
  editing?: boolean;
  suggestedName?: string;
}) {
  const ssh = provider.id === 'existing_ssh';
  return (
    <div>
      <FormField layout="setting" label={ssh ? 'Key name' : 'Account name'}>
        <input
          className={inputClass}
          value={value.name}
          required={editing}
          placeholder={suggestedName}
          onChange={(event) => onChange({ ...value, name: event.target.value })}
        />
      </FormField>
      <FormField layout="setting" label={provider.secret_label ?? 'Credential'}>
        {ssh ? (
          <textarea
            className={`${inputClass} font-mono`}
            rows={4}
            required={!editing}
            value={value.secret}
            onChange={(event) => onChange({ ...value, secret: event.target.value })}
            autoComplete="off"
            autoCorrect="off"
            spellCheck={false}
            placeholder={editing ? 'Leave blank to keep the current key' : undefined}
          />
        ) : (
          <input
            className={inputClass}
            type="password"
            required={!editing}
            value={value.secret}
            onChange={(event) => onChange({ ...value, secret: event.target.value })}
            autoComplete="new-password"
            placeholder={editing ? 'Leave blank to keep the current credential' : undefined}
          />
        )}
      </FormField>
      <ProviderFields
        fields={provider.connection_fields}
        values={value.values}
        onChange={(values) => onChange({ ...value, values })}
      />
    </div>
  );
}

/**
 * Choose one of a provider's saved accounts, or one of the saved SSH keys.
 * Nothing is added here: Settings' Compute tab adds, checks and edits them.
 */
export function CredentialPicker({
  provider,
  connections,
  value,
  onChange,
  error = null,
  suppressUnverified = false,
  requireHostKeys = false,
}: {
  provider: ComputeProvider;
  connections: ComputeConnection[];
  value: CredentialDraft;
  onChange: (value: CredentialDraft) => void;
  error?: string | null;
  suppressUnverified?: boolean;
  /** The server checks the host keys saved on this SSH key. */
  requireHostKeys?: boolean;
}) {
  const [editingSelection, setEditingSelection] = useState<string | null>(null);
  const fieldset = useRef<HTMLFieldSetElement>(null);
  useEffect(() => {
    if (error) fieldset.current?.focus();
  }, [error]);
  const saved = connections.filter((item) => item.provider_id === provider.id);
  const label = credentialLabel(provider.id, provider.label);
  const ssh = provider.id === 'existing_ssh';
  const selection = credentialChoice(value.selection, saved);
  const selected = saved.find((item) => item.id === selection);
  const choosing = saved.length > 0 && (!selected || editingSelection === selection);
  const picker = useRef<HTMLButtonElement>(null);
  const changeButton = useRef<HTMLButtonElement>(null);
  const wasChoosing = useRef(choosing);
  useEffect(() => {
    if (wasChoosing.current !== choosing) {
      if (choosing) picker.current?.focus();
      else changeButton.current?.focus();
    }
    wasChoosing.current = choosing;
  }, [choosing]);
  return (
    <fieldset ref={fieldset} tabIndex={-1} className="ui-focus-ring min-w-0 space-y-3 rounded">
      <legend className={`float-left w-full border-b border-border pb-2 ${SECTION_HEADING}`}>
        {label}
      </legend>
      <div className="clear-both" />
      {saved.length === 0 && (
        <EmptyState>
          No {ssh ? 'SSH key' : label} is saved yet. Add {ssh ? 'one' : 'it'} under Settings →
          Compute, then choose it here.
        </EmptyState>
      )}
      {selected && !choosing && (
        <div className="flex items-center justify-between gap-3">
          <span className="text-sm text-foreground">{selected.name}</span>
          <button
            type="button"
            ref={changeButton}
            aria-label={`Change ${label}`}
            className={`text-sm ${TEXT_LINK}`}
            onClick={() => setEditingSelection(selection)}
          >
            Change
          </button>
        </div>
      )}
      {choosing && (
        <Select
          ref={picker}
          aria-label={`Use ${label}`}
          className={inputClass}
          required
          value={selection}
          onValueChange={(next) => {
            onChange({ ...value, selection: next, secret: '' });
            setEditingSelection(null);
          }}
          options={[
            { value: '', label: 'Select…' },
            ...saved.map((item) => ({
              value: item.id,
              label: item.status === 'rejected' ? `${item.name} (rejected)` : item.name,
            })),
          ]}
        />
      )}
      {selected && choosing && (
        <button
          type="button"
          className={`text-sm ${TEXT_LINK}`}
          onClick={() => setEditingSelection(null)}
        >
          Done
        </button>
      )}
      <AddInSettings providerId={provider.id} another={saved.length > 0} />
      <Notice error className="my-3">
        {error}
      </Notice>
      <CredentialNotes
        selected={selected}
        requireHostKeys={requireHostKeys}
        suppressUnverified={suppressUnverified}
      />
    </fieldset>
  );
}

/** The link to Settings' Compute tab, where an account or key of this provider is added. */
function AddInSettings({ providerId, another }: { providerId: string; another: boolean }) {
  const what = providerId === 'existing_ssh' ? 'SSH key' : 'account';
  return (
    <Link href={credentialSetupHref(providerId)} className={`inline-block text-sm ${TEXT_LINK}`}>
      {another ? `Add another ${what}` : `Add an ${what}`} in Settings
    </Link>
  );
}

/** What the chosen account or key still needs before this server can use it. */
export function CredentialNotes({
  selected,
  requireHostKeys,
  suppressUnverified,
}: {
  selected: ComputeConnection | undefined;
  requireHostKeys: boolean;
  suppressUnverified: boolean;
}) {
  if (!selected) return null;
  return (
    <>
      {requireHostKeys && !hasHostKeys(selected) && (
        <p className={WARNING_TEXT}>
          {selected.name} has no verified host keys, which this server checks. Add them to it under
          Settings → Compute.
        </p>
      )}
      {selected.blocked_reasons
        .filter((reason) => !suppressUnverified || reason.code !== 'connection_unverified')
        .map((reason) => (
          <p key={reason.code} className={WARNING_TEXT}>
            {reason.message}
          </p>
        ))}
    </>
  );
}
