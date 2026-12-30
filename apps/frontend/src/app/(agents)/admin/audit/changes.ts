// Reads the shapes in which a change is recorded: `changes: {field: {previous, value}}`; `from` and
// `to`; and `old_<name>` beside `new_<name>`, each a single value or a whole snapshot. Earlier rows
// stay in the log, with `changes` beside `old_values` and a secret as `[redacted]`.

import { inSentence } from '@/components/features/admin/values/inSentence';
import { amountInWords } from '@/lib/amounts';
import { isRecord } from '@/lib/record';

import { holdsConnection, textValue, type RecordNames } from './recordNames';

type Details = Record<string, unknown>;

/** What the audit log says about a setting. The definitions that the server publishes have it. */
export interface NamedSetting {
  document?: string;
  /** The key of the page of Settings that has it, and the title of its group there. */
  page?: string;
  group?: string;
  key: string;
  label: string;
  unit?: string | null;
  /** What 0 means where it is not an amount. */
  zero?: string | null;
  choices?: { value: string; label: string }[] | null;
  /** What a text is the ID of. Without one it is any of them. */
  refers_to?: string | null;
  /** A list that is stored as one text. */
  comma_separated?: boolean;
  /** The document that its default is a value of. */
  default_from?: string | null;
  /** What it is where nobody saved another value. An empty one is none. */
  default?: unknown;
  /** What it is while it has no value, in words. */
  unset?: string | null;
}

/**
 * Saves of settings, which are named by what they changed: where that was, and what a cleared value
 * is if the setting itself does not say.
 */
export const SETTING_SAVES: Record<
  string,
  { cleared?: string; on: (host: string) => string | null }
> = {
  'agent.settings.update': { on: () => null },
  'agent.host_settings.set': { cleared: 'Default', on: () => 'All servers' },
  'agent.runner_host.set_settings': { cleared: 'As every server', on: (host) => host },
};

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

/** Whose setting it is, by a part of its key, where others have one of the same name. */
const WHOSE: [part: string, name: string][] = [
  ['cloudlab', 'CloudLab'],
  ['chameleon', 'Chameleon'],
  ['server_setup.control', 'Control plane server'],
  ['smtp', 'SMTP'],
  ['tencent_ses', 'Tencent SES'],
  ['tencent_sms', 'Tencent SMS'],
  ['github', 'GitHub'],
  ['gitlab', 'GitLab'],
];
const whoseIs = ({ key, document }: NamedSetting) =>
  document === 'sandbox-archive' ? 'Archive' : WHOSE.find(([part]) => key.includes(part))?.[1];

/**
 * The name the setting has now. Where others have the same, `CloudLab lease length` says whose it
 * is, or `Request timeout, MCP connections` where it stands. `definitions` are those that `field`
 * can be of, and `all` has the settings of other documents too.
 */
export function changeField(
  field: string,
  definitions: NamedSetting[],
  all: NamedSetting[] = definitions,
): string {
  const setting = definitions.find((item) => item.key === field);
  if (!setting && holdsConnection(field))
    return field === 'connection_id' ? 'Cloud account' : 'SSH key';
  if (!setting) return field;
  const { label, group } = setting;
  const alike = (item: NamedSetting) => item.label === label && item.key !== field;
  const whose = whoseIs(setting);
  const others = definitions.filter(alike);
  if (whose) return others.length || all.some(alike) ? `${whose} ${inSentence(label)}` : label;
  return group && others.some((other) => !whoseIs(other)) ? `${label}, ${group}` : label;
}

/** What a value of a setting is called on its page, where that is not the value itself. */
function settingValue(value: unknown, setting: NamedSetting): string | undefined {
  if (value === 0 && setting.zero) return setting.zero;
  if (typeof value === 'number') return amountInWords(value, setting.unit ?? undefined);
  if (value === '' && setting.refers_to === 'server') return 'Any server';
  return setting.choices?.find((choice) => choice.value === String(value))?.label;
}

/** The entries of a list, whether it was recorded as one or as the text it is stored as. */
function entriesIn(value: unknown, setting: NamedSetting | undefined): unknown[] | undefined {
  if (Array.isArray(value)) return value;
  if (typeof value !== 'string' || !setting?.comma_separated) return undefined;
  return value.split(',').flatMap((entry) => entry.trim() || []);
}

export function changeValue(
  value: unknown,
  field: string,
  definitions: NamedSetting[],
  names?: RecordNames,
): string {
  if (value === undefined) return 'Not recorded';
  const definition = definitions.find((item) => item.key === field);
  if (value === null)
    return definition?.unset ?? ((definition?.default ?? '') === '' ? 'Not set' : 'Default');
  const entries = entriesIn(value, definition);
  if (entries && !entries.length) return definition?.unset ?? 'Not set';
  if (entries) return entries.map((entry) => oneValue(entry, field, definition, names)).join(', ');
  return oneValue(value, field, definition, names);
}

/** A value that is there, or one entry of a list. */
function oneValue(
  value: unknown,
  field: string,
  definition: NamedSetting | undefined,
  names?: Pick<RecordNames, 'known' | 'gone'>,
): string {
  const said = definition && settingValue(value, definition);
  if (said !== undefined) return said;
  if (typeof value === 'string') return value === '' ? 'Not set' : textValue(value, field, names);
  if (typeof value === 'boolean') return value ? 'On' : 'Off';
  if (typeof value === 'number') return String(value);
  return JSON.stringify(value);
}
