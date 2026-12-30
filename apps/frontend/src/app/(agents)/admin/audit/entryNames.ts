import type { AdminAuditLogEntry } from '@/lib/api/admin';
import { asRecord } from '@/lib/record';

import { auditChanges, SETTING_SAVES } from './changes';
import { holdsConnection, SETUPS, unnamed, type RecordNames } from './recordNames';
import { documentsOf } from './savedSettings';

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

/** Those of them that have no name in `names`, and are not known to be gone. */
export const unnamedIn = (
  entries: AdminAuditLogEntry[],
  names: Pick<RecordNames, 'known' | 'gone'>,
): string[] => unnamed(entries.flatMap(connectionsOf), names);

/** Whether an entry is about a server itself. */
export const isAboutServer = ({ target_type: type, target_id: id }: AdminAuditLogEntry) =>
  type === 'compute_server' || (type === 'host' && id !== 'any');

/**
 * The IDs of the servers in an entry, with every text that was saved for all servers: one of those
 * settings is a server.
 */
function serversOf(entry: AdminAuditLogEntry): string[] {
  const { host, new_host: next } = asRecord(entry.details);
  const forAll = documentsOf(entry)?.includes('servers');
  const changed = auditChanges(entry.details)
    .filter(({ field }) => field === 'host' || forAll)
    .flatMap(({ before, after }) => [before, after]);
  return [isAboutServer(entry) && entry.target_id, host, next, ...changed].filter(
    (id): id is string => typeof id === 'string' && id !== '',
  );
}

/** Whether an entry has the IDs of server setups. */
export const listsSetups = ({ details }: AdminAuditLogEntry) =>
  auditChanges(details).some(({ field }) => field === SETUPS);

const savesSettings = ({ action, target_type: type }: AdminAuditLogEntry) =>
  type === 'setting' || action in SETTING_SAVES;

/** Whether an entry has a name that is still on its way. */
export const waitsForName = (entry: AdminAuditLogEntry, names: RecordNames) =>
  (names.reading && unnamedIn([entry], names).length > 0) ||
  (names.readingServers && serversOf(entry).length > 0) ||
  (names.readingSettings && savesSettings(entry)) ||
  (names.readingSetups === true && listsSetups(entry));

/**
 * Whether what an entry says was done has a name in it, and not its values alone. A list has it in
 * one line, as its outline is. One with the name of a server may take two, see `waitsInWords`.
 */
export const isNamedByIt = (entry: AdminAuditLogEntry) =>
  isAboutConnection(entry) || entry.action in SETTING_SAVES;

/** Whether `what`, which an entry says was done, has a name in it that is still on its way. */
export const waitsInWords = (what: string, entry: AdminAuditLogEntry, names: RecordNames) =>
  isNamedByIt(entry)
    ? waitsForName(entry, names)
    : names.readingServers && serversOf(entry).some((id) => what.includes(id));
