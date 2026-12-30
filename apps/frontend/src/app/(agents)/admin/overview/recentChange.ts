// What one row of "Recent changes" says: what was done, and under it to what, and the value before
// and after, where the audit record has them.

import type { AdminAuditLogEntry } from '@/lib/api/admin';

import type { NamedSetting } from '../audit/changes';
import { changesInWords, describeRow } from '../audit/describe';
import type { RecordNames } from '../audit/recordNames';

/** What names the things in an audit record, as far as it has been read. */
export interface ChangeNames {
  /** Of the settings. */
  definitions: NamedSetting[];
  records: RecordNames;
}

export function recentChange(
  entry: AdminAuditLogEntry,
  { definitions, records }: ChangeNames,
): { text: string; detail: string | null } {
  const { what: text, target, values } = describeRow(entry, definitions, records);
  const [first, ...more] =
    values.length > 0 || text.includes('(was ')
      ? values
      : changesInWords(entry, definitions, records);
  const change = more.length > 0 ? `${first} and ${more.length} more` : first;
  return { text, detail: [target, change].filter(Boolean).join(' · ') || null };
}
