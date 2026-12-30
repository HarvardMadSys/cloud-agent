import type { AdminAuditLogEntry } from '@/lib/api/admin';

import { auditChanges, SETTING_SAVES } from './changes';
import { holdsConnection, unnamed, type RecordNames } from './recordNames';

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

const savesSettings = ({ action, target_type: type }: AdminAuditLogEntry) =>
  type === 'setting' || action in SETTING_SAVES;

/** Whether an entry has a name that is still on its way. */
export const waitsForName = (entry: AdminAuditLogEntry, names: RecordNames) =>
  (names.reading && unnamedIn([entry], names).length > 0) ||
  (names.readingSettings && savesSettings(entry));

/** Whether what an entry says was done has such a name in it, and not its values alone. */
export const isNamedByIt = (entry: AdminAuditLogEntry) =>
  isAboutConnection(entry) || entry.action in SETTING_SAVES;
