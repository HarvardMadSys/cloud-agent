import Link from 'next/link';

import type {
  ComputeCatalog,
  ComputeConnection,
  ComputeField,
  ComputeProvider,
} from '@/lib/api/compute';
import { Badge } from '@/components/ui/Badge';
import { Fact, Facts } from '@/components/ui/Facts';
import { Section } from '@/components/ui/Section';

import { providerSetting, SSH_KEY_SETTING } from './ComputeCredentials';
import { EMPTY_VALUE, LINK_REACH } from '../console';
import { fromAddServer } from '../servers/add/fromAddServer';
import { buttonClass, TEXT_LINK, WARNING_TEXT } from './compute-ui';
import SshKeyFacts from './SshKeyFacts';
import SshKeyName from './SshKeyName';

/** A saved setting as Add server shows it: the catalog gives its saved value as the default. */
export function settingShown(field: ComputeField): string {
  const value = field.default;
  if (Array.isArray(value)) return value.join(', ');
  return value === undefined || value === null ? '' : String(value).trim();
}

/** The one saved SSH key every machine signs in with, as the catalog names it. */
function oneSshKey(
  catalog: ComputeCatalog,
  connections: ComputeConnection[],
): ComputeConnection | undefined {
  return connections.find(
    (connection) =>
      connection.provider_id === 'existing_ssh' && connection.id === catalog.ssh_connection_id,
  );
}

/**
 * The one SSH key every server signs in with, named in Settings → Servers,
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
  return { needed, key: needed ? oneSshKey(catalog, connections) : undefined };
}

/** The SSH key among the settings, by which `changed` names it. */
export const SIGN_IN_KEY = 'ssh_key';

/** Another administrator changed the value beside it while the form was open. */
const Changed = () => <Badge tone="warning">Changed</Badge>;

/** The line an existing machine needs before it can be signed in to. */
export function KeyToInstall({
  sshKey,
  changed,
}: {
  sshKey: ComputeConnection | undefined;
  changed: boolean;
}) {
  if (!sshKey) return null;
  return (
    <Section title="Let the service sign in">
      <div className="space-y-3 pt-2.5">
        <p className="text-sm leading-6 text-secondary">
          Add this key to ~/.ssh/authorized_keys on the server first.
        </p>
        {changed && <Changed />}
        <SshKeyName sshKey={sshKey} />
        <SshKeyFacts connection={sshKey} />
      </div>
    </Section>
  );
}

/** The required settings this server needs that Settings has left blank. */
export function missingSettings(fields: ComputeField[]): ComputeField[] {
  return fields.filter((field) => field.required && !settingShown(field));
}

/**
 * What a new cloud server takes from the settings. It is set there, never
 * here: the server request leaves it out and the control plane fills it in.
 */
export function FromSettings({
  provider,
  fields,
  signIn: { needed, key },
  changed,
}: {
  provider: ComputeProvider;
  fields: ComputeField[];
  signIn: ReturnType<typeof signInKey>;
  /** The keys of the values that are others than before. */
  changed: string[];
}) {
  if (!fields.length && !needed) return null;
  const missing = missingSettings(fields);
  // The first that is missing, or where they begin.
  const [first] = [...missing, ...fields];
  const href = fromAddServer(providerSetting(provider.id, first?.key ?? 'duration'));
  return (
    <Section
      title="From settings"
      actions={
        <Link className={`text-sm ${TEXT_LINK} ${LINK_REACH}`} href={href}>
          {provider.label} settings
        </Link>
      }
    >
      <Facts>
        {fields.map((field) => {
          const value = settingShown(field);
          return (
            <Fact key={field.key} label={field.label}>
              <span className={value ? undefined : EMPTY_VALUE} title={value || undefined}>
                {value || 'Not set'}
              </span>
              {changed.includes(field.key) && (
                <>
                  {' '}
                  <Changed />
                </>
              )}
            </Fact>
          );
        })}
        {needed && (
          <Fact label="SSH key">
            {key ? (
              <>
                {changed.includes(SIGN_IN_KEY) && <Changed />}
                <SshKeyName sshKey={key} />
                <Link
                  className={`text-sm ${TEXT_LINK} ${LINK_REACH}`}
                  href={fromAddServer(SSH_KEY_SETTING)}
                >
                  Change the SSH key
                </Link>
              </>
            ) : (
              <span className={EMPTY_VALUE}>None yet</span>
            )}
          </Fact>
        )}
      </Facts>
      {missing.length > 0 && (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-3 pt-2.5">
          <p className={WARNING_TEXT}>
            Set {missing.map((field) => field.label).join(', ')} first.
          </p>
          <Link className={buttonClass} href={href}>
            Open {provider.label} settings
          </Link>
        </div>
      )}
    </Section>
  );
}
