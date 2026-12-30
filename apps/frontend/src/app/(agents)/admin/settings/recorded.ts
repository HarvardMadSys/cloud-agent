// What the audit trail has of a setting, in the words that its row uses.
import type { SettingField, SettingValue } from '@/components/features/admin/values/types';
import { valueInWords } from '@/components/features/admin/values/words';
import type { SettingPlace } from '@/lib/api/admin';
import type { SettingChange } from '@/lib/api/adminConfiguration';

import { holdsConnection, textValue, unnamed, type RecordNames } from '../audit/recordNames';
import { entriesOf, type Catalogue } from './catalogue';

/** What the records of a setting are asked for by. */
export const placeOf = ({ document, host, allocation, key }: SettingField): SettingPlace => ({
  document,
  key,
  ...(host ? { host } : {}),
  ...(allocation ? { allocation_id: allocation } : {}),
});

/** What is said of a value for which no record names anybody. */
export const UNTOLD: Record<SettingChange['origin'], string> = {
  save: 'Not recorded',
  earlier: 'Before changes were recorded',
  unrecorded: 'No record of this change',
};

/**
 * The setting a record is about, unless this release has it no more. Most that a server has a value
 * of its own for are those of every server.
 */
export function recordedField(
  { fields, ofOneServer }: Catalogue,
  { document, key }: Pick<SettingPlace, 'document' | 'key'>,
): SettingField | undefined {
  const among = (one: string) =>
    [...fields, ...ofOneServer].find((field) => field.document === one && field.key === key);
  return among(document) ?? (document === 'server' ? among('servers') : undefined);
}

/** A recorded value as the control of its setting takes it. Null is no value, as in the record. */
export const recordedValue = (
  { kind }: SettingField,
  value: SettingChange['value'],
): SettingValue | null => (value !== null && kind === 'list' ? entriesOf(String(value)) : value);

/** The IDs of the cloud accounts and SSH keys that `changes` were from and to. */
export const connectionsIn = (changes: SettingChange[]): string[] =>
  changes
    .filter(({ key }) => holdsConnection(key))
    .flatMap(({ previous, value }) => [previous, value])
    .filter((id): id is string => typeof id === 'string' && id !== '');

/** Whether the name of one of them is still on its way. */
export const isNameComing = (change: SettingChange, names: RecordNames) =>
  names.reading && unnamed(connectionsIn([change]), names).length > 0;

export function recordedInWords(
  field: SettingField | undefined,
  value: SettingChange['value'],
  { document = field?.document, names }: { document?: string; names?: RecordNames } = {},
): string {
  if (!field) return value === null ? 'Not set' : String(value);
  // The value that the deployment has now was not saved, so it is not the one of a record. Nor is
  // the reason why something cannot be chosen now.
  const choices = field.choices?.map((one) => ({ ...one, label: one.name ?? one.label }));
  const saved = { ...field, given: undefined, choices };
  const recorded = recordedValue(field, value);
  if (recorded !== null) {
    const words = valueInWords(saved, recorded);
    // An account or a key has the words of the audit log, and so has what is no choice now.
    const isId =
      field.kind === 'choice' &&
      typeof recorded === 'string' &&
      recorded !== '' &&
      (words === recorded || holdsConnection(field.key));
    return isId ? textValue(recorded, field.key, names) : words;
  }
  // Having none has words of its own, such as "Any server".
  if (field.default === '') return valueInWords(saved, '');
  // The record does not say which value that was, and the default may have been another one then.
  return document === 'server' ? 'As every server' : 'Default';
}

/**
 * A secret is not recorded, only whether one was saved before and after. The words are those of the
 * audit log.
 */
export function secretInWords({ previous, value }: Pick<SettingChange, 'previous' | 'value'>) {
  if (!value) return 'Cleared';
  return previous ? 'Replaced' : 'Set';
}

/** The value before a change and after it. Of a text too long to record there is the start. */
export function changeInWords(
  field: SettingField | undefined,
  change: SettingChange,
  names?: RecordNames,
): [before: string, after: string] {
  const { document, previous, value, secret } = change;
  if (secret) return [previous ? 'Set' : 'Not set', secretInWords(change)];
  const say = (
    recorded: SettingChange['value'],
    cut: SettingChange['value_cut'],
    final: unknown,
  ) => {
    if (cut) return `${cut.start}…`;
    return recorded === null && final
      ? 'Not recorded'
      : recordedInWords(field, recorded, { document, names });
  };
  return [
    say(previous, change.previous_cut, change.final),
    say(value, change.value_cut, change.value_final),
  ];
}
