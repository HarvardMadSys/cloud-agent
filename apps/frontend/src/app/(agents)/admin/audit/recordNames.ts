import type { ComputeConnection, ComputeSetup } from '@/lib/api/compute';
import type { ServerName } from '@/lib/api/serverNames';

import { setupName } from '../settings/servers/references';

interface RecordName {
  name: string;
  kind: 'server' | 'account' | 'key' | 'setup';
}

/**
 * What the console calls the servers, cloud accounts, SSH keys and server setups that a record has
 * the ID of.
 */
export interface RecordNames {
  /** By ID. */
  known: ReadonlyMap<string, RecordName>;
  /** The IDs of accounts and keys that were removed since. */
  gone: ReadonlySet<string>;
  /** Whether the names of accounts and keys that are not here are on their way. */
  reading: boolean;
  /** Whether those of the servers are. */
  readingServers: boolean;
  /** Whether what the settings are called is. */
  readingSettings: boolean;
  /** Whether those of the server setups are, which only the list of auto-scaling has. */
  readingSetups?: boolean;
}

const NONE: ReadonlySet<string> = new Set();
/** The setting that has the IDs of server setups. */
export const SETUPS = 'deployment_profiles';

export function recordNames(
  servers: ReadonlyMap<string, Pick<ServerName, 'name'>>,
  connections: Pick<ComputeConnection, 'id' | 'name' | 'provider_id'>[],
  {
    gone = NONE,
    reading = false,
    readingServers = false,
    readingSettings = false,
  }: Partial<RecordNames> = {},
): RecordNames {
  const known = new Map<string, RecordName>();
  for (const [host, { name }] of servers) known.set(host, { name, kind: 'server' });
  for (const { id, name, provider_id: provider } of connections)
    known.set(id, { name, kind: provider === 'existing_ssh' ? 'key' : 'account' });
  return { known, gone, reading, readingServers, readingSettings };
}

/** `names` with those of the server setups, once they are read. */
export function withSetups(
  names: RecordNames,
  setups: readonly Pick<ComputeSetup, 'id' | 'label'>[] | null,
  readingSetups = false,
): RecordNames {
  if (!setups?.length) return readingSetups ? { ...names, readingSetups } : names;
  const known = new Map(names.known);
  for (const setup of setups)
    known.set(setup.id, { name: setupName(setup, setups), kind: 'setup' });
  return { ...names, known };
}

/** Those of `ids` that have no name here, and are not known to be gone. */
export const unnamed = (
  ids: string[],
  { known, gone }: Pick<RecordNames, 'known' | 'gone'>,
): string[] => [...new Set(ids)].filter((id) => !known.has(id) && !gone.has(id));

/** Whether a field holds the ID of a cloud account (`connection_id`) or of an SSH key. */
export const holdsConnection = (field: string) => field.endsWith('connection_id');

/** A recorded text, which may be the ID of something that has a name. */
export function textValue(
  value: string,
  field: string,
  names?: Pick<RecordNames, 'known' | 'gone'>,
): string {
  const found = names?.known.get(value);
  if (found && (found.kind !== 'setup' || field === SETUPS)) return found.name;
  return holdsConnection(field) && names?.gone.has(value) ? `${value} (removed)` : value;
}
