import Link from 'next/link';

import { FormField, type FieldLayout } from '@/components/ui/FormField';
import {
  saveComputeConnection,
  type ComputeConnection,
  type ComputeProvider,
} from '@/lib/api/compute';

import { LINK_REACH } from '../console';
import { fromAddServer } from '../servers/add/fromAddServer';
import { SSH_KEYS } from '../settings/servers/addresses';
import {
  initialFields,
  inputClass,
  parseFields,
  ProviderFields,
  TEXT_LINK,
  WARNING_TEXT,
} from './compute-ui';

export interface CredentialDraft {
  name: string;
  values: Record<string, string>;
  secret: string;
}

/** What the choice of an account says after its name, by the account's status. */
export const UNUSABLE: Record<string, string> = {
  rejected: ' (refused)',
  needs_token: ' (token needed)',
};

export function credentialLabel(providerId: string, providerName?: string): string {
  return providerId === 'existing_ssh' ? 'SSH key' : `${providerName ?? providerId} account`;
}

export function initialCredential(provider: ComputeProvider | undefined): CredentialDraft {
  return { name: '', values: initialFields(provider?.connection_fields ?? []), secret: '' };
}

/** The settings of the servers. */
export const CREDENTIALS_SETUP = '/admin/settings/servers';
/** The settings of the pool that adds and removes servers by itself. */
export const AUTOSCALING_SETTINGS = '/admin/settings/auto-scaling';
/** The one SSH key every server and Server setup's machine sign in with. */
export const SSH_KEY_SECTION = 'compute-setting-ssh-key';
/** A provider's saved defaults there, such as CloudLab's. */
export function providerSettingsSection(providerId: string): string {
  return `compute-setting-${providerId}`;
}

/**
 * The saved account a choice names. One saved is the choice until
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

/** Save what an account's or SSH key's form changed. An empty credential keeps the one it has. */
export async function saveCredential(
  provider: ComputeProvider,
  id: string,
  revision: number,
  draft: CredentialDraft,
  { configuration = true }: { configuration?: boolean } = {},
): Promise<ComputeConnection> {
  const { connection } = await saveComputeConnection(
    {
      name: draft.name,
      provider_id: provider.id,
      ...(draft.secret ? { secret: draft.secret } : {}),
      expected_revision: revision,
      ...(configuration
        ? { configuration: parseFields(provider.connection_fields, draft.values) }
        : {}),
    },
    id,
  );
  return connection;
}

/** An account or key as its form starts out: without its credential, which is never sent back. */
export function savedCredential(connection: ComputeConnection): CredentialDraft {
  return {
    name: connection.name,
    values: Object.fromEntries(
      Object.entries(connection.configuration).map(([key, value]) => [key, String(value)]),
    ),
    secret: '',
  };
}

export function CredentialFields({
  provider,
  value,
  onChange,
  editing = false,
  needed = false,
  suggestedName,
  layout = 'setting',
}: {
  provider: ComputeProvider;
  value: CredentialDraft;
  onChange: (value: CredentialDraft) => void;
  editing?: boolean;
  /** The saved token is not used until it is entered again. */
  needed?: boolean;
  suggestedName?: string;
  layout?: FieldLayout;
}) {
  const ssh = provider.id === 'existing_ssh';
  return (
    <div className={layout === 'stacked' ? 'space-y-4' : undefined}>
      <FormField layout={layout} label={ssh ? 'Key name' : 'Account name'}>
        <input
          className={inputClass}
          value={value.name}
          required={editing}
          placeholder={suggestedName}
          onChange={(event) => onChange({ ...value, name: event.target.value })}
        />
      </FormField>
      <FormField layout={layout} label={provider.secret_label ?? 'Credential'}>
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
            placeholder={
              needed
                ? 'Enter the token again'
                : editing
                  ? 'Leave blank to keep the current credential'
                  : undefined
            }
          />
        )}
      </FormField>
      <ProviderFields
        fields={provider.connection_fields}
        values={value.values}
        onChange={(values) => onChange({ ...value, values })}
        layout={layout}
      />
    </div>
  );
}

/** What the chosen account or key still needs before this server can use it. */
export function CredentialNotes({
  selected,
  requireHostKeys = false,
  suppressUnverified = false,
}: {
  selected: ComputeConnection | undefined;
  /** The server checks the host keys saved on this SSH key. */
  requireHostKeys?: boolean;
  suppressUnverified?: boolean;
}) {
  if (!selected) return null;
  return (
    <>
      {requireHostKeys && !hasHostKeys(selected) && (
        <p className={WARNING_TEXT}>
          {selected.name} has no verified host keys, which this server checks. Add them to it under{' '}
          <Link href={fromAddServer(SSH_KEYS)} className={`${TEXT_LINK} ${LINK_REACH}`}>
            SSH keys
          </Link>
          .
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
