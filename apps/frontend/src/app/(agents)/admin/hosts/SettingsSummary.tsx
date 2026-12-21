import Link from 'next/link';

import type {
  ComputeCatalog,
  ComputeConnection,
  ComputeField,
  ComputeProvider,
} from '@/lib/api/compute';

import { CREDENTIALS_SETUP, SSH_KEY_SECTION, providerSettingsSection } from './ComputeCredentials';
import { buttonClass } from './compute-ui';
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
    <section
      className="space-y-3 border-t border-gray-200 pt-5 dark:border-white/10"
      aria-label="SSH key"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">SSH key</h3>
        <Link className="text-sm underline underline-offset-2" href={href}>
          Change the SSH key
        </Link>
      </div>
      {sshKey ? (
        <>
          <SshKeyName sshKey={sshKey} />
          <p className="text-sm">
            Every server signs in with this key.
            {install && " Add its public key to the SSH user's ~/.ssh/authorized_keys here."}
          </p>
          {install && <SshKeyFacts connection={sshKey} />}
        </>
      ) : (
        <div
          role="alert"
          className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-500/25 dark:bg-amber-500/10 dark:text-amber-200"
        >
          <p>
            Choose the SSH key every server signs in with, under SSH key in Settings → Compute,
            before adding this server.
          </p>
          <Link className={`${buttonClass} mt-3 bg-white dark:bg-gray-900`} href={href}>
            Open SSH key settings
          </Link>
        </div>
      )}
    </section>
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
    <section
      className="space-y-3 border-t border-gray-200 pt-5 dark:border-white/10"
      aria-label={title}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">{title}</h3>
        <Link className="text-sm underline underline-offset-2" href={href}>
          Change in Settings → Compute
        </Link>
      </div>
      <dl className="grid gap-x-4 gap-y-2 text-sm sm:grid-cols-[auto_minmax(0,1fr)]">
        {fields.map((field) => {
          const value = shown(field);
          return (
            <div key={field.key} className="contents">
              <dt className="text-gray-500 dark:text-gray-400">{field.label}</dt>
              <dd
                className={`min-w-0 truncate ${value ? '' : 'text-gray-500 dark:text-gray-400'}`}
                title={value || undefined}
              >
                {value || 'Not set'}
              </dd>
            </div>
          );
        })}
      </dl>
      {missing.length > 0 && (
        <div
          role="alert"
          className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-500/25 dark:bg-amber-500/10 dark:text-amber-200"
        >
          <p>
            Set {missing.map((field) => field.label).join(', ')} under {provider.label} defaults in
            Settings → Compute before adding this server.
          </p>
          <Link className={`${buttonClass} mt-3 bg-white dark:bg-gray-900`} href={href}>
            Open {provider.label} settings
          </Link>
        </div>
      )}
    </section>
  );
}
