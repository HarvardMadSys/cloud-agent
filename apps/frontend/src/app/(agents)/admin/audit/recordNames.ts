import type { ComputeConnection } from '@/lib/api/compute';
import type { ServerName } from '@/lib/api/serverNames';

interface RecordName {
  name: string;
  kind: 'server' | 'account' | 'key';
}

/** What the console calls the servers, cloud accounts and SSH keys that a record has the ID of. */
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
}

const NONE: ReadonlySet<string> = new Set();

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
  const name = names?.known.get(value)?.name;
  if (name !== undefined) return name;
  return holdsConnection(field) && names?.gone.has(value) ? `${value} (removed)` : value;
}
