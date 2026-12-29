// What one row of "Recent changes" says: what was done, and under it the value before and after,
// where the audit record has them.

import type { AdminAuditLogEntry, HostSettingDefinition } from '@/lib/api/admin';
import type { AdminSettingDefinition } from '@/lib/api/adminSettings';
import type { ServerName } from '@/lib/api/serverNames';
import { asRecord } from '@/lib/record';

import {
  auditChanges,
  changeField,
  changeValue,
  type AuditChange,
  type NamedSetting,
} from '../audit/changes';
import { describeAuditEntry } from '../audit/describe';

/** What names the things in an audit record, as far as it has been read. */
export interface ChangeNames {
  /** The settings that servers take. */
  hostSettings: HostSettingDefinition[];
  /** The deployment's own settings. */
  settings: AdminSettingDefinition[];
  servers: Map<string, ServerName>;
}

/** Saves of settings, which are named by what they changed and not by the form they were in. */
const SETTINGS = new Set([
  'agent.settings.update',
  'agent.host_settings.set',
  'agent.runner_host.set_settings',
]);

function settingsOf(names: ChangeNames): NamedSetting[] {
  return [...names.settings, ...names.hostSettings];
}

function fieldName(field: string, names: ChangeNames): string {
  const label = changeField(field, settingsOf(names));
  return label === field ? field.replace(/[._]/g, ' ') : label;
}

function valueOf(value: unknown, field: string, names: ChangeNames): string {
  if (typeof value === 'boolean') return value ? 'On' : 'Off';
  return changeValue(value, field, settingsOf(names));
}

/** `Off → On`, or `Enabled: Off → On and 2 more` where the field is not named yet. */
function valuesOf(changes: AuditChange[], named: boolean, names: ChangeNames): string {
  const [{ field, before, after }] = changes;
  const values = `${valueOf(before, field, names)} → ${valueOf(after, field, names)}`;
  const first = named ? values : `${fieldName(field, names)}: ${values}`;
  return changes.length > 1 ? `${first} and ${changes.length - 1} more` : first;
}

export function recentChange(
  entry: AdminAuditLogEntry,
  names: ChangeNames,
): { text: string; detail: string | null } {
  const details = asRecord(entry.details);
  const server = names.servers.get(String(details.host ?? ''))?.name;
  const changes = auditChanges(entry.details).filter(({ field }) => field !== 'revision');
  if (SETTINGS.has(entry.action) && changes.length > 0) {
    const where = details.host ? ` on ${server ?? String(details.host)}` : '';
    const one = changes.length === 1;
    return {
      text: `Changed ${one ? fieldName(changes[0].field, names) : `${changes.length} settings`}${where}`,
      detail: valuesOf(changes, one, names),
    };
  }
  const text = describeAuditEntry(
    server ? { ...entry, details: { ...details, host: server } } : entry,
    names.hostSettings,
  );
  const target = entry.target_label;
  const lines = [
    target && !text.includes(target) ? target : null,
    changes.length > 0 && !text.includes('(was ') ? valuesOf(changes, false, names) : null,
  ].filter(Boolean);
  return { text, detail: lines.length > 0 ? lines.join(' · ') : null };
}
