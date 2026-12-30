// Reads the shapes in which a change is recorded: `changes: {field: {previous, value}}`; `from` and
// `to`; and `old_<name>` beside `new_<name>`, each a single value or a whole snapshot. Earlier rows
// stay in the log, with `changes` beside `old_values` and a secret as `[redacted]`.

import { isRecord } from '@/lib/record';

import { formatSettingValue } from '../hosts/settings';
import { holdsConnection, textValue, type RecordNames } from './recordNames';

type Details = Record<string, unknown>;

/** What the audit log says about a setting. The definitions that the server publishes have it. */
export interface NamedSetting {
  document?: string;
  key: string;
  label: string;
  unit?: string | null;
  /** What 0 means where it is not an amount. */
  zero?: string | null;
  choices?: { value: string; label: string }[] | null;
  /** What a text is the ID of. Without one it is any of them. */
  refers_to?: string | null;
}

/** Saves of settings, which are named by what they changed: what a cleared value is, and where. */
export const SETTING_SAVES: Record<string, { cleared: string; where: (host: string) => string }> = {
  'agent.settings.update': { cleared: 'Not set', where: () => '' },
  'agent.host_settings.set': { cleared: 'Default', where: () => ' for all servers' },
  'agent.runner_host.set_settings': {
    cleared: 'Settings value',
    where: (host) => ` on ${host}`,
  },
};

/** The documents that an action changes, where a key alone would name a setting of another one. */
const DOCUMENTS: Record<string, string[]> = {
  'agent.compute.allocation.policy': ['lease'],
  'agent.compute.cloudlab_autoscaling.set': ['autoscaling'],
  'agent.runner_host.set_settings': ['server', 'servers'],
  'agent.runner_host.set_slots': ['server'],
};
/** What only a server's own page sets. */
const OF_ONE_SERVER = ['server', 'lease'];

/** The definitions to read the changes of `action` with. */
export function definitionsFor(action: string, definitions: NamedSetting[]): NamedSetting[] {
  const own = DOCUMENTS[action];
  return definitions.filter(
    ({ document }) =>
      document === undefined || (own ? own.includes(document) : !OF_ONE_SERVER.includes(document)),
  );
}

export interface AuditChange {
  field: string;
  /** `undefined` when the row did not record it. */
  before: unknown;
  after: unknown;
  /** What came into a list and what went, where the row says it. The list itself may be cut. */
  moved?: string;
}

function same(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

interface Pair {
  previous: unknown;
  value: unknown;
  /** Of a list. */
  added?: unknown;
  removed?: unknown;
}

function isPair(value: unknown): value is Pair {
  return isRecord(value) && 'previous' in value && 'value' in value;
}

const REDACTED = '[redacted]';

/** A secret's value is never recorded, only whether there was one before and after. */
function secretChange(field: string, before: boolean, after: boolean): AuditChange {
  return {
    field,
    before: before ? 'Set' : null,
    after: after ? (before ? 'Replaced' : 'Set') : 'Cleared',
  };
}

/** `Added lab.edu, removed old.edu`, with the first three of many. */
function movedIn(added: unknown, removed: unknown): string | undefined {
  const said = (verb: string, entries: unknown) => {
    if (!Array.isArray(entries) || entries.length === 0) return [];
    const more = entries.length > 3 ? ` and ${entries.length - 3} more` : '';
    return [`${verb} ${entries.slice(0, 3).join(', ')}${more}`];
  };
  const parts = [...said('added', added), ...said('removed', removed)].join(', ');
  return parts ? parts.charAt(0).toUpperCase() + parts.slice(1) : undefined;
}

/** The fields under `changes`; `before` is `undefined` where the row did not record it. */
export function settingChanges(details: Details): AuditChange[] {
  if (!isRecord(details.changes)) return [];
  const old = isRecord(details.old_values) ? details.old_values : null;
  return Object.entries(details.changes).map(([field, value]) => {
    if (!isPair(value)) return { field, before: old ? old[field] : undefined, after: value };
    if ('secret' in value || value.previous === REDACTED || value.value === REDACTED) {
      return secretChange(field, Boolean(value.previous), Boolean(value.value));
    }
    const change = { field, before: value.previous, after: value.value };
    const moved = movedIn(value.added, value.removed);
    return moved ? { ...change, moved } : change;
  });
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

/** The name the setting has now, with its key where another setting has the same name. */
export function changeField(field: string, definitions: NamedSetting[]): string {
  const label = definitions.find((item) => item.key === field)?.label;
  if (!label && holdsConnection(field))
    return field === 'connection_id' ? 'Cloud account' : 'SSH key';
  if (!label) return field;
  const shared = definitions.some((item) => item.label === label && item.key !== field);
  return shared ? `${label} (${field})` : label;
}

/** What a value of a setting is called on its page, where that is not the value itself. */
function settingValue(value: unknown, setting: NamedSetting): string | undefined {
  if (value === 0 && setting.zero) return setting.zero;
  if (typeof value === 'number') {
    return formatSettingValue({ unit: setting.unit ?? undefined }, value);
  }
  if (value === '' && setting.refers_to === 'server') return 'Any server';
  return setting.choices?.find((choice) => choice.value === value)?.label;
}

export function changeValue(
  value: unknown,
  field: string,
  definitions: NamedSetting[],
  names?: RecordNames,
): string {
  if (value === undefined) return 'Not recorded';
  if (value === null) return 'Not set';
  const definition = definitions.find((item) => item.key === field);
  const said = definition && settingValue(value, definition);
  if (said !== undefined) return said;
  if (typeof value === 'string') return value === '' ? 'Empty' : textValue(value, field, names);
  if (typeof value === 'boolean') return value ? 'On' : 'Off';
  if (typeof value === 'number') return String(value);
  return JSON.stringify(value);
}
