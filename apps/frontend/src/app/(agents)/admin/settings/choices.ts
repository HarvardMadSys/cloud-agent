// What a setting that names something saved elsewhere can be set to: a server, an account, a key.
import type { SettingField, SettingValue } from '@/components/features/admin/values/types';
import type { SettingDefinition } from '@/lib/api/adminConfiguration';
import type { ComputeConnection, ComputeSetup } from '@/lib/api/compute';

import { setupChoices, sshKeyChoices } from './servers/references';

/** The servers, accounts, keys and setups that a setting can name. */
export interface ServerChoices {
  /** By host id. */
  names: ReadonlyMap<string, string>;
  /** Those that can take a new sandbox now. Null until they are read. */
  available: readonly string[] | null;
  /**
   * How many there are, as their page counts them, or how many report in where what the console
   * has created cannot be read. Null until that is read, and left out where nothing can be.
   */
  count?: number | null;
  /** The saved accounts and SSH keys. Null until they are read. */
  connections?: readonly ComputeConnection[] | null;
  setups?: readonly ComputeSetup[] | null;
  /** The providers that the control plane can ask for servers. Null until they are read. */
  providers?: readonly string[] | null;
  /** Whether the control plane has the key that it keeps credentials with. */
  keepsCredentials?: boolean;
  /** Whether the pool has servers. Null until it is read. */
  poolInUse?: boolean | null;
  /** The folder for sandboxes that a provider prepares on each new server, by the provider's ID. */
  folders?: Readonly<Record<string, string>>;
}

export const nameOf = ({ names }: ServerChoices, host: string) => names.get(host) ?? host;

/** Any server, then by name those that can take a sandbox now and the saved one in any state. */
function serverChoices(servers: ServerChoices, saved: string) {
  const hosts = new Set(servers.available);
  if (saved) hosts.add(saved);
  const choices = [...hosts].map((host) => ({ value: host, label: nameOf(servers, host) }));
  choices.sort((a, b) => a.label.localeCompare(b.label, 'en', { numeric: true }));
  return [{ value: '', label: 'Any server' }, ...choices];
}

/** The choices of `definition`, which has `saved` now. An account's depend on the provider. */
export function choicesOf(
  { choices, refers_to: reference }: SettingDefinition,
  saved: SettingValue,
  servers: ServerChoices,
): SettingField['choices'] {
  if (reference === 'server') return serverChoices(servers, String(saved));
  if (reference === 'ssh-key') {
    return withNone(sshKeyChoices(servers.connections ?? null, String(saved)));
  }
  if (reference === 'server-setup') {
    return setupChoices(servers.setups ?? null, Array.isArray(saved) ? saved : []);
  }
  return choices ?? undefined;
}

/** The same with the choice of none. */
export const withNone = (choices: NonNullable<SettingField['choices']>) => [
  { value: '', label: 'Not set' },
  ...choices,
];
