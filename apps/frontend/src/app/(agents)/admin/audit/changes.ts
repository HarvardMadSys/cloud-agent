// Reads the four shapes in which a change is recorded: `changes: {key: {previous, value}}`;
// `changes` beside `old_values`; `from` and `to`; and `old_<name>` beside `new_<name>`, each a
// single value or a whole snapshot.

import type { HostSettingDefinition } from '@/lib/api/admin';

import { formatSettingValue } from '../hosts/settings';

type Details = Record<string, unknown>;

export interface AuditChange {
  field: string;
  /** `undefined` when the row did not record it. */
  before: unknown;
  after: unknown;
}

function isRecord(value: unknown): value is Details {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function same(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

function isPair(value: unknown): value is { previous: unknown; value: unknown } {
  return isRecord(value) && 'previous' in value && 'value' in value;
}

function settingChanges(details: Details): AuditChange[] {
  if (!isRecord(details.changes)) return [];
  const old = isRecord(details.old_values) ? details.old_values : null;
  return Object.entries(details.changes).map(([field, value]) =>
    isPair(value)
      ? { field, before: value.previous, after: value.value }
      : { field, before: old ? old[field] : undefined, after: value },
  );
}

function compare(field: string, before: unknown, after: unknown): AuditChange[] {
  if (!isRecord(before) && !isRecord(after)) return [{ field, before, after }];
  const left = isRecord(before) ? before : {};
  const right = isRecord(after) ? after : {};
  const fields = [...new Set([...Object.keys(left), ...Object.keys(right)])];
  return fields.map((key) => ({
    field: key,
    before: isRecord(before) ? left[key] : undefined,
    after: right[key],
  }));
}

function namedPairs(details: Details): AuditChange[] {
  const changes: AuditChange[] = [];
  if ('to' in details) changes.push(...compare('value', details.from, details.to));
  for (const key of Object.keys(details)) {
    const name = key.slice('old_'.length);
    if (key.startsWith('old_') && `new_${name}` in details) {
      changes.push(...compare(name, details[key], details[`new_${name}`]));
    }
  }
  return changes;
}

export function auditChanges(details: Details | null): AuditChange[] {
  if (!details) return [];
  return [...settingChanges(details), ...namedPairs(details)].filter(
    (change) => !same(change.before, change.after),
  );
}

export function changeField(field: string, definitions: HostSettingDefinition[]): string {
  return definitions.find((item) => item.key === field)?.label ?? field;
}

export function changeValue(
  value: unknown,
  field: string,
  definitions: HostSettingDefinition[],
): string {
  if (value === undefined) return 'Not recorded';
  if (value === null) return 'Not set';
  const definition = definitions.find((item) => item.key === field);
  if (definition && typeof value === 'number') return formatSettingValue(definition, value);
  if (typeof value === 'string') return value === '' ? 'Empty' : value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  return JSON.stringify(value);
}
