import type { AdminAuditLogEntry } from '@/lib/api/admin';
import type { ComputeConnection } from '@/lib/api/compute';
import type { ServerName } from '@/lib/api/serverNames';

import { auditChanges, holdsConnection, SETTING_SAVES } from './changes';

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
  /** Whether what the settings are called is. */
  readingSettings: boolean;
}

const NONE: ReadonlySet<string> = new Set();

export function recordNames(
  servers: ReadonlyMap<string, Pick<ServerName, 'name'>>,
  connections: Pick<ComputeConnection, 'id' | 'name' | 'provider_id'>[],
  { gone = NONE, reading = false, readingSettings = false }: Partial<RecordNames> = {},
): RecordNames {
  const known = new Map<string, RecordName>();
  for (const [host, { name }] of servers) known.set(host, { name, kind: 'server' });
  for (const { id, name, provider_id: provider } of connections)
    known.set(id, { name, kind: provider === 'existing_ssh' ? 'key' : 'account' });
  return { known, gone, reading, readingSettings };
}

/** Whether an entry is about a cloud account or an SSH key itself. */
export const isAboutConnection = ({ target_type: type }: AdminAuditLogEntry) =>
  type === 'compute_connection';

/** The IDs of the cloud accounts and SSH keys in an entry. */
export function connectionsOf(entry: AdminAuditLogEntry): string[] {
  const ids = auditChanges(entry.details)
    .filter(({ field }) => holdsConnection(field))
    .flatMap(({ before, after }) => [before, after])
    .filter((id): id is string => typeof id === 'string' && id !== '');
  return isAboutConnection(entry) ? [entry.target_id, ...ids] : ids;
}

/** Those of `ids` that have no name here, and are not known to be gone. */
export const unnamed = (
  ids: string[],
  { known, gone }: Pick<RecordNames, 'known' | 'gone'>,
): string[] => [...new Set(ids)].filter((id) => !known.has(id) && !gone.has(id));

/** The same of the cloud accounts and SSH keys in `entries`. */
export const unnamedIn = (
  entries: AdminAuditLogEntry[],
  names: Pick<RecordNames, 'known' | 'gone'>,
): string[] => unnamed(entries.flatMap(connectionsOf), names);

const savesSettings = ({ action, target_type: type }: AdminAuditLogEntry) =>
  type === 'setting' || action in SETTING_SAVES;

/** Whether an entry has a name that is still on its way. */
export const waitsForName = (entry: AdminAuditLogEntry, names: RecordNames) =>
  (names.reading && unnamedIn([entry], names).length > 0) ||
  (names.readingSettings && savesSettings(entry));

/** Whether what an entry says was done has such a name in it, and not its values alone. */
export const isNamedByIt = (entry: AdminAuditLogEntry) =>
  isAboutConnection(entry) || entry.action in SETTING_SAVES;
