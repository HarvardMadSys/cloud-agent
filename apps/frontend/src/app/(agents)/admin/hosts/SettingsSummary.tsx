import Link from 'next/link';

import type {
  ComputeCatalog,
  ComputeConnection,
  ComputeField,
  ComputeProvider,
} from '@/lib/api/compute';
import { Fact, Facts } from '@/components/ui/Facts';
import { Section } from '@/components/ui/Section';

import { CREDENTIALS_SETUP, SSH_KEY_SECTION, providerSettingsSection } from './ComputeCredentials';
import { EMPTY_VALUE } from '../console';
import { buttonClass, TEXT_LINK, WARNING_TEXT } from './compute-ui';
import SshKeyFacts from './SshKeyFacts';
import SshKeyName from './SshKeyName';

/** A saved setting as Add server shows it: the catalog gives its saved value as the default. */
function shown(field: ComputeField): string {
  const value = field.default;
  if (Array.isArray(value)) return value.join(', ');
  return value === undefined || value === null ? '' : String(value).trim();
}

/**
 * The one SSH key every server signs in with, named in Settings → Compute,
 * and whether this server needs it: every server does, except a resource only
 * tracked, or a cloud server not set up for sandboxes.
 */
export function signInKey(
  catalog: ComputeCatalog,
  provider: ComputeProvider | undefined,
  connections: ComputeConnection[],
  observeOnly: boolean,
): { needed: boolean; key: ComputeConnection | undefined } {
  const needed = Boolean(
    provider &&
    !observeOnly &&
    (provider.requires_ssh_connection || provider.id === 'existing_ssh'),
  );
  const key = connections.find(
    (item) => item.provider_id === 'existing_ssh' && item.id === catalog.ssh_connection_id,
  );
  return { needed, key: needed ? key : undefined };
}

/**
 * The SSH key a new server signs in with, as Add server shows it: chosen once
 * in Settings, never here. A machine that already exists must hold its public
 * half, so for one the public key is shown to install.
 */
export function SshKeySummary({
  needed,
  sshKey,
  install,
}: {
  needed: boolean;
  sshKey: ComputeConnection | undefined;
  /** An existing machine: it must hold the key's public half already. */
  install: boolean;
}) {
  if (!needed) return null;
  const href = `${CREDENTIALS_SETUP}#${SSH_KEY_SECTION}`;
  return (
    <Section
      level={3}
      title="SSH key"
      actions={
        <Link className={`text-sm ${TEXT_LINK}`} href={href}>
          Change the SSH key
        </Link>
      }
    >
      {sshKey ? (
        <div className="space-y-3 pt-2.5">
          <SshKeyName sshKey={sshKey} />
          {install && (
            <>
              <p className="text-sm leading-6 text-secondary">
                Add its public key to ~/.ssh/authorized_keys on the server first.
              </p>
              <SshKeyFacts connection={sshKey} />
            </>
          )}
        </div>
      ) : (
        <div role="alert" className="pt-2.5">
          <p className={WARNING_TEXT}>
            Choose the SSH key new servers sign in with, under SSH key in Settings → Compute, before
            adding this server.
          </p>
          <Link className={`${buttonClass} mt-3`} href={href}>
            Open SSH key settings
          </Link>
        </div>
      )}
    </Section>
  );
}

/** The required settings this server needs that Settings has left blank. */
export function missingSettings(fields: ComputeField[]): ComputeField[] {
  return fields.filter((field) => field.required && !shown(field));
}

/**
 * What a new server takes from its provider's saved settings. They are set in
 * Settings → Compute, never here: the server request leaves them out and the
 * control plane fills them from the saved values.
 */
export default function SettingsSummary({
  provider,
  fields,
}: {
  provider: ComputeProvider | undefined;
  fields: ComputeField[];
}) {
  if (!provider || !fields.length) return null;
  const missing = missingSettings(fields);
  const href = `${CREDENTIALS_SETUP}#${providerSettingsSection(provider.id)}`;
  const title = `${provider.label} settings`;
  return (
    <Section
      level={3}
      title={title}
      actions={
        <Link className={`text-sm ${TEXT_LINK}`} href={href}>
          Change in Settings → Compute
        </Link>
      }
    >
      <Facts>
        {fields.map((field) => {
          const value = shown(field);
          return (
            <Fact key={field.key} label={field.label}>
              <span className={value ? undefined : EMPTY_VALUE} title={value || undefined}>
                {value || 'Not set'}
              </span>
            </Fact>
          );
        })}
      </Facts>
      {missing.length > 0 && (
        <div role="alert" className="pt-2.5">
          <p className={WARNING_TEXT}>
            Set {missing.map((field) => field.label).join(', ')} under {provider.label} defaults in
            Settings → Compute before adding this server.
          </p>
          <Link className={`${buttonClass} mt-3`} href={href}>
            Open {provider.label} settings
          </Link>
        </div>
      )}
    </Section>
  );
}
