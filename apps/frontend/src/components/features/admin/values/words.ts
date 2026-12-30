import { amountInWords } from '@/lib/amounts';
import { cachedRelativeTimeFormat } from '@/lib/intlCache';

import { listDay } from '../dates';
import type { Change, Rollout, Saved, SettingField, SettingValue, ValueRef } from './types';
import { countOf, ENGLISH_VALUE_WORDS, type ValueWords } from './valueWords';

export { countOf };

/** One name for a value among all documents. */
export const idOf = ({ document, host, allocation, key }: ValueRef) =>
  [document, host ?? allocation ?? '', key].join('/');

/** What names a value, without what else is known of it. */
export const refOf = ({ document, host, allocation, key }: ValueRef): ValueRef => ({
  document,
  ...(host ? { host } : {}),
  ...(allocation ? { allocation } : {}),
  key,
});

/** Whether both are stored together: two servers have a document each. */
export const inOneDocument = (one: Omit<ValueRef, 'key'>, other: Omit<ValueRef, 'key'>) =>
  idOf({ ...one, key: '' }) === idOf({ ...other, key: '' });

export function sameValue(first: SettingValue, second: SettingValue): boolean {
  if (Array.isArray(first) && Array.isArray(second)) {
    return first.length === second.length && first.every((entry, at) => entry === second[at]);
  }
  return Object.is(first, second);
}

export const isEmpty = (value: SettingValue) =>
  value === '' || (Array.isArray(value) && value.length === 0);

/** `value` as the info icon and the review write it: `4 hours`, `On`, `No limit`, `Not set`. */
export function valueInWords(
  field: SettingField,
  value: SettingValue,
  words: ValueWords = ENGLISH_VALUE_WORDS,
): string {
  const { settings } = words;
  const notSet = field.given?.value ?? words.notSet;
  if (field.kind === 'secret') return value ? settings.set : notSet;
  if (typeof value === 'boolean') return value ? settings.on : settings.off;
  const choice = field.choices?.find((one) => one.value === value);
  if (choice) return choice.label;
  if (isEmpty(value)) return field.unset ?? notSet;
  if (typeof value === 'number') {
    return value === 0 && field.zero ? field.zero : amountInWords(value, field.unit);
  }
  if (!Array.isArray(value)) return value;
  const nameOf = (entry: string) =>
    field.choices?.find((one) => one.value === entry)?.label ?? entry;
  return words.list(value.map(nameOf));
}

/** Where the value is set that the deployment has for it, while that one is used. */
export const sourceOf = ({ given, kind }: SettingField, value: SettingValue) =>
  (kind === 'secret' ? !value : isEmpty(value)) ? given?.source : undefined;

const lowerFirst = (text: string) => text.charAt(0).toLowerCase() + text.slice(1);

/** The same inside a line, where only what the administrator wrote keeps its capitals. */
export function valueInLine(field: SettingField, value: SettingValue, words?: ValueWords): string {
  const text = valueInWords(field, value, words);
  const ours =
    typeof value === 'boolean' || isEmpty(value) || (value === 0 && field.zero !== undefined);
  return ours ? lowerFirst(text) : text;
}

/** What is saved. A default that is edited in the same review is the one of after the save. */
export const valueNow = (field: SettingField, { value, followsDefault }: Saved): SettingValue =>
  followsDefault ? field.default : value;

/** What `to: null` leaves the setting at. */
export const valueWithout = (field: SettingField, { everyServer }: Saved): SettingValue =>
  field.kind === 'secret' ? false : (everyServer ?? field.default);

/** Whether this is a server's setting that has no value of its own, but the one of every server. */
export const followsAll = ({ everyServer, own }: Saved) => everyServer !== undefined && !own;

/** Whether `draft` is what such a server has from all of them. */
export const isShared = (saved: Saved, draft: SettingValue | null) =>
  followsAll(saved) && draft !== null && sameValue(draft, saved.value);

/** Whether saving `draft` would change what is stored. */
export function isChange(field: SettingField, saved: Saved, draft: SettingValue | null): boolean {
  // What is used now is not what is stored, so saving the same replaces it.
  if (saved.problem !== undefined) return field.kind !== 'secret' || draft !== '';
  if (field.kind === 'secret') return draft === null ? saved.value === true : draft !== '';
  if (saved.followsDefault) return draft !== null && !sameValue(draft, field.default);
  // Whether a server has a value of its own counts, even where it is the one of every server now.
  if (saved.everyServer !== undefined) {
    if (draft === null) return saved.own === true;
    if (!saved.own) return true;
  }
  return !sameValue(draft ?? valueWithout(field, saved), saved.value);
}

/**
 * The line under a name: `Default 2 hours`, where the value differs and the default says much, or
 * what the setting is without a value.
 */
export function defaultInLine(
  field: SettingField,
  value: SettingValue,
  words: ValueWords = ENGLISH_VALUE_WORDS,
): string | null {
  if (field.unset !== undefined && isEmpty(value)) return field.unset;
  if (field.kind === 'secret' || field.kind === 'list' || field.kind === 'longText') return null;
  if (isEmpty(field.default) || sameValue(value, field.default)) return null;
  return words.defaultIs(valueInLine(field, field.default, words));
}

const digits = (count: number) => count.toLocaleString('en-US');

function limits(
  field: SettingField,
  { bytes, characters }: ValueWords,
): [lowest: string | null, highest: string | null] {
  const amount = (value: number | undefined) =>
    value === undefined ? null : amountInWords(value, field.unit);
  if (field.kind === 'number') return [amount(field.minimum), amount(field.maximum)];
  const { minimumBytes, maximumLength } = field;
  return [
    minimumBytes === undefined ? null : bytes(digits(minimumBytes)),
    // Every text has a limit; only a long one comes near it.
    field.kind === 'longText' && maximumLength !== undefined
      ? characters(digits(maximumLength))
      : null,
  ];
}

/** `1 minute to 1 day`, `At least 32 bytes`, or null where anything is allowed. */
export function allowedInWords(
  field: SettingField,
  words: ValueWords = ENGLISH_VALUE_WORDS,
): string | null {
  const [lowest, highest] = limits(field, words);
  if (lowest && highest) return words.range(lowest, highest);
  if (lowest) return words.atLeast(lowest);
  return highest && words.atMost(highest);
}

function numberRefusal(field: SettingField, value: number, words: ValueWords): string | null {
  if (Number.isNaN(value)) return words.enterNumber;
  const { minimum = Number.NEGATIVE_INFINITY, maximum = Number.POSITIVE_INFINITY } = field;
  if (value < minimum || value > maximum) {
    const [lowest, highest] = limits(field, words);
    if (lowest && highest) return words.between(lowest, highest);
    return words.sentence(allowedInWords(field, words) ?? '');
  }
  return field.integer && !Number.isInteger(value) ? words.enterWholeNumber : null;
}

/** Why the limits of `field` refuse `value`, said while it is typed. */
export function refusalOf(
  field: SettingField,
  value: SettingValue | null,
  words: ValueWords = ENGLISH_VALUE_WORDS,
): string | null {
  if (typeof value === 'number') return numberRefusal(field, value, words);
  if (typeof value !== 'string' || !value) return null;
  const { minimumBytes = 0, maximumLength = Number.POSITIVE_INFINITY } = field;
  if (new TextEncoder().encode(value).length < minimumBytes) {
    return words.sentence(words.atLeast(words.bytes(digits(minimumBytes))));
  }
  // In code points, as the server counts.
  return [...value].length > maximumLength
    ? words.sentence(words.atMost(words.characters(digits(maximumLength))))
    : null;
}

/** What the control plane says of the value of `field`, without the name, which its row has. */
export function saidInRow({ key }: Pick<SettingField, 'key'>, message: string): string {
  const named = ` (${key})`;
  const at = message.indexOf(named);
  if (at < 0 || !message.startsWith('Invalid value for ')) return message;
  return `Invalid value${message.slice(at + named.length)}`;
}

/** Whether the consequence of `field` follows from `change`. */
export function hasConsequence(
  field: SettingField,
  { from, to }: Pick<Change, 'from' | 'to'>,
  after: SettingValue,
) {
  const when = field.consequence?.when;
  if (!when || sameValue(from, after)) return false;
  if (when === 'lowered') {
    const before = isEmpty(from) ? field.usedWithout : Number(from);
    // A number that is not known may be the higher or the lower.
    return before === undefined || isEmpty(after) || Number(after) < before;
  }
  // Secrets say only whether they were set, and a new one is another one.
  if (when === 'changed') {
    return field.kind === 'secret'
      ? from === true && to !== null
      : !isEmpty(from) && !isEmpty(after);
  }
  if (when === 'set') return field.kind === 'secret' ? to !== null : !isEmpty(after);
  return sameValue(when.to, after);
}

/** `new turns`, inside a sentence. */
export const appliesInLine = (field: SettingField) =>
  field.appliesTo ? lowerFirst(field.appliesTo) : null;

const AGO: [Intl.RelativeTimeFormatUnit, seconds: number][] = [
  ['day', 86_400],
  ['hour', 3600],
  ['minute', 60],
];

/** `2 minutes ago`, and after a week the day. */
export function agoInWords(at: string, now = Date.now()): string {
  const seconds = (now - Date.parse(at)) / 1000;
  if (seconds >= 7 * 86_400) return listDay(new Date(at), now);
  const [unit, size] = AGO.find(([, least]) => seconds >= least) ?? [];
  if (!unit || !size) return 'just now';
  return cachedRelativeTimeFormat('en', 'always', { numeric: 'always' }).format(
    -Math.floor(seconds / size),
    unit,
  );
}

/** `3 servers`, or `2 of 3 servers, not yet cedar`. */
export function rolloutInWords({ using, notYet }: Rollout): string {
  if (!notYet.length) return countOf(using, 'server');
  const all = countOf(using + notYet.length, 'server');
  return `${using} of ${all}, not yet ${notYet.join(', ')}`;
}

/** Said of a save where nothing tells whether the server made it. */
export const ANSWER_LOST = 'The answer was lost. The page shows what is stored now.';
