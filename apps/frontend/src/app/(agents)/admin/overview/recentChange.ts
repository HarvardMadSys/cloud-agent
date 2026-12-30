// What one row of "Recent changes" says: what was done, and under it the value before and after,
// where the audit record has them.

import type { AdminAuditLogEntry } from '@/lib/api/admin';
import { asRecord } from '@/lib/record';

import {
  auditChanges,
  changeField,
  changeValue,
  SETTING_SAVES,
  type AuditChange,
  type NamedSetting,
} from '../audit/changes';
import { describeAuditEntry } from '../audit/describe';
import type { RecordNames } from '../audit/recordNames';

/** What names the things in an audit record, as far as it has been read. */
export interface ChangeNames {
  /** Of the settings. */
  definitions: NamedSetting[];
  records: RecordNames;
}

function fieldName(field: string, names: ChangeNames): string {
  const label = changeField(field, names.definitions);
  return label === field ? field.replace(/[._]/g, ' ') : label;
}

function valueOf(value: unknown, field: string, names: ChangeNames): string {
  if (typeof value === 'boolean') return value ? 'On' : 'Off';
  return changeValue(value, field, names.definitions, names.records);
}

/** `Off → On`, or `Enabled: Off → On and 2 more` where the field is not named yet. */
function valuesOf(changes: AuditChange[], named: boolean, names: ChangeNames): string {
  const [{ field, before, after, moved }] = changes;
  const values = moved ?? `${valueOf(before, field, names)} → ${valueOf(after, field, names)}`;
  const first = named ? values : `${fieldName(field, names)}: ${values}`;
  return changes.length > 1 ? `${first} and ${changes.length - 1} more` : first;
}

export function recentChange(
  entry: AdminAuditLogEntry,
  names: ChangeNames,
): { text: string; detail: string | null } {
  const details = asRecord(entry.details);
  const server = names.records.known.get(String(details.host ?? ''))?.name;
  const changes = auditChanges(entry.details).filter(({ field }) => field !== 'revision');
  if (entry.action in SETTING_SAVES && changes.length > 0) {
    const where = details.host ? ` on ${server ?? String(details.host)}` : '';
    const one = changes.length === 1;
    return {
      text: `Changed ${one ? fieldName(changes[0].field, names) : `${changes.length} settings`}${where}`,
      detail: valuesOf(changes, one, names),
    };
  }
  const text = describeAuditEntry(entry, names.definitions, names.records);
  const target = entry.target_label;
  const lines = [
    target && !text.includes(target) ? target : null,
    changes.length > 0 && !text.includes('(was ') ? valuesOf(changes, false, names) : null,
  ].filter(Boolean);
  return { text, detail: lines.length > 0 ? lines.join(' · ') : null };
}
