// What the audit trail has of a setting, in the words that its row uses.
import type { SettingField, SettingValue } from '@/components/features/admin/values/types';
import { valueInWords } from '@/components/features/admin/values/words';
import type { SettingPlace } from '@/lib/api/admin';
import type { SettingChange } from '@/lib/api/adminConfiguration';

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
  { published, ofOneServer }: Catalogue,
  { document, key }: Pick<SettingPlace, 'document' | 'key'>,
): SettingField | undefined {
  const among = (one: string) =>
    [...published, ...ofOneServer].find((field) => field.document === one && field.key === key);
  return among(document) ?? (document === 'server' ? among('servers') : undefined);
}

/** A recorded value as the control of its setting takes it. Null is no value, as in the record. */
export const recordedValue = (
  { kind }: SettingField,
  value: SettingChange['value'],
): SettingValue | null => (value !== null && kind === 'list' ? entriesOf(String(value)) : value);

export function recordedInWords(
  field: SettingField | undefined,
  value: SettingChange['value'],
  document = field?.document,
): string {
  if (!field) return value === null ? 'Not set' : String(value);
  const given = recordedValue(field, value);
  if (given !== null) return valueInWords(field, given);
  // Having none has words of its own, such as "Any server".
  if (field.default === '') return valueInWords(field, '');
  // The record does not say which value that was, and the default may have been another one then.
  return document === 'server' ? 'As every server' : 'Default';
}

/** A secret is not recorded, only whether there was one before and after. */
export function secretInWords({ previous, value }: Pick<SettingChange, 'previous' | 'value'>) {
  if (!value) return 'Removed';
  return previous ? 'Replaced' : 'Set';
}

/** The value before a change and after it. Of a text too long to record there is the start. */
export function changeInWords(
  field: SettingField | undefined,
  change: SettingChange,
): [before: string, after: string] {
  const { document, previous, value, secret } = change;
  if (secret) return [previous ? 'Set' : 'Not set', secretInWords(change)];
  const say = (
    recorded: SettingChange['value'],
    cut: SettingChange['value_cut'],
    final: unknown,
  ) => {
    if (cut) return `${cut.start}…`;
    return recorded === null && final ? 'Not recorded' : recordedInWords(field, recorded, document);
  };
  return [
    say(previous, change.previous_cut, change.final),
    say(value, change.value_cut, change.value_final),
  ];
}
