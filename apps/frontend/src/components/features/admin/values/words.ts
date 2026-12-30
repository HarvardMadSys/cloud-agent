import { amountInWords } from '@/lib/amounts';
import { cachedRelativeTimeFormat } from '@/lib/intlCache';

import type { Change, Rollout, Saved, SettingField, SettingValue, ValueRef } from './types';

/** One name for a value among all documents. */
export const idOf = ({ document, host, key }: ValueRef) => [document, host ?? '', key].join('/');

export function sameValue(first: SettingValue, second: SettingValue): boolean {
  if (Array.isArray(first) && Array.isArray(second)) {
    return first.length === second.length && first.every((entry, at) => entry === second[at]);
  }
  return Object.is(first, second);
}

const isEmpty = (value: SettingValue) =>
  value === '' || (Array.isArray(value) && value.length === 0);

/** `value` as the info icon and the review write it: `4 hours`, `On`, `No limit`, `Not set`. */
export function valueInWords(field: SettingField, value: SettingValue): string {
  if (field.kind === 'secret') return value ? 'Set' : 'Not set';
  if (typeof value === 'boolean') return value ? 'On' : 'Off';
  const choice = field.choices?.find((one) => one.value === value);
  if (choice) return choice.label;
  if (isEmpty(value)) return field.unset ?? 'Not set';
  if (typeof value === 'number') {
    return value === 0 && field.zero ? field.zero : amountInWords(value, field.unit);
  }
  return Array.isArray(value) ? value.join(', ') : value;
}

const lowerFirst = (words: string) => words.charAt(0).toLowerCase() + words.slice(1);

/** The same inside a line, where only what the administrator wrote keeps its capitals. */
export function valueInLine(field: SettingField, value: SettingValue): string {
  const words = valueInWords(field, value);
  const ours =
    typeof value === 'boolean' || isEmpty(value) || (value === 0 && field.zero !== undefined);
  return ours ? lowerFirst(words) : words;
}

/** What `to: null` leaves the setting at. */
export const valueWithout = (field: SettingField, { everyServer }: Saved): SettingValue =>
  field.kind === 'secret' ? false : (everyServer ?? field.default);

/** Whether this is a server's setting that has no value of its own, but the one of every server. */
export const followsAll = ({ everyServer, own }: Saved) => everyServer !== undefined && !own;

/** Whether `draft` is what such a server has from all of them. */
export const isShared = (saved: Saved, draft: SettingValue | null) =>
  followsAll(saved) && draft !== null && sameValue(draft, saved.value);

/** Said after a value that a server has because every server has it. */
export const AS_EVERY_SERVER = ', as every server';

/** Whether saving `draft` would change what is stored. */
export function isChange(field: SettingField, saved: Saved, draft: SettingValue | null): boolean {
  // What is used now is not what is stored, so saving the same replaces it.
  if (saved.problem !== undefined) return field.kind !== 'secret' || draft !== '';
  if (field.kind === 'secret') return draft === null ? saved.value === true : draft !== '';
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
export function defaultInLine(field: SettingField, value: SettingValue): string | null {
  if (field.unset !== undefined && isEmpty(value)) return field.unset;
  if (field.kind === 'secret' || field.kind === 'list' || field.kind === 'longText') return null;
  if (isEmpty(field.default) || sameValue(value, field.default)) return null;
  return `Default ${valueInLine(field, field.default)}`;
}

function limits(field: SettingField): [lowest: string | null, highest: string | null] {
  const words = (value: number | undefined) =>
    value === undefined ? null : amountInWords(value, field.unit);
  if (field.kind === 'number') return [words(field.minimum), words(field.maximum)];
  const count = (value: number | undefined, what: string) =>
    value === undefined ? null : `${value.toLocaleString('en-US')} ${what}`;
  return [
    count(field.minimumBytes, 'bytes'),
    // Every text has a limit; only a long one comes near it.
    count(field.kind === 'longText' ? field.maximumLength : undefined, 'characters'),
  ];
}

/** `1 minute to 1 day`, `At least 32 bytes`, or null where anything is allowed. */
export function allowedInWords(field: SettingField): string | null {
  const [lowest, highest] = limits(field);
  if (lowest && highest) return `${lowest} to ${highest}`;
  if (lowest) return `At least ${lowest}`;
  return highest && `At most ${highest}`;
}

function numberRefusal(field: SettingField, value: number): string | null {
  if (Number.isNaN(value)) return 'Enter a number.';
  const { minimum = Number.NEGATIVE_INFINITY, maximum = Number.POSITIVE_INFINITY } = field;
  if (value < minimum || value > maximum) {
    const [lowest, highest] = limits(field);
    if (lowest && highest) return `Between ${lowest} and ${highest}.`;
    return `${allowedInWords(field)}.`;
  }
  return field.integer && !Number.isInteger(value) ? 'Enter a whole number.' : null;
}

/** Why the limits of `field` refuse `value`, said while it is typed. */
export function refusalOf(field: SettingField, value: SettingValue | null): string | null {
  if (typeof value === 'number') return numberRefusal(field, value);
  if (typeof value !== 'string' || !value) return null;
  const { minimumBytes = 0, maximumLength = Number.POSITIVE_INFINITY } = field;
  if (new TextEncoder().encode(value).length < minimumBytes) {
    return `At least ${minimumBytes.toLocaleString('en-US')} bytes.`;
  }
  // In code points, as the server counts.
  return [...value].length > maximumLength
    ? `At most ${maximumLength.toLocaleString('en-US')} characters.`
    : null;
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
    // The number that it has without a value is not known here, and may be the higher or the lower.
    return isEmpty(from) || isEmpty(after) || Number(after) < Number(from);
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

/** `Applies to new turns`. */
export const appliesInWords = (field: SettingField) =>
  field.appliesTo ? `Applies to ${lowerFirst(field.appliesTo)}` : null;

/** `1 setting`, `3 changes`. */
export const countOf = (count: number, one: string) => `${count} ${one}${count === 1 ? '' : 's'}`;

const AGO: [Intl.RelativeTimeFormatUnit, seconds: number][] = [
  ['day', 86_400],
  ['hour', 3600],
  ['minute', 60],
];

/** `2 minutes ago`. */
export function agoInWords(at: string, now = Date.now()): string {
  const seconds = (now - Date.parse(at)) / 1000;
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
export const ANSWER_LOST = 'No answer came to this save. The page shows what is stored now.';
export const ANSWER_LOST_UNREAD =
  'No answer came to this save, and the settings could not be read again.';
