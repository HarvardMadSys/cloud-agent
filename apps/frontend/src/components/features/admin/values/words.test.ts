import { describe, expect, it } from 'vitest';

import type { Saved, SettingField, SettingValue } from './types';
import {
  agoInWords,
  allowedInWords,
  defaultInLine,
  hasConsequence,
  isChange,
  refusalOf,
  valueInLine,
  valueInWords,
} from './words';

const field = (over: Partial<SettingField>): SettingField => ({
  document: 'settings',
  key: 'one',
  label: 'One',
  path: ['Tasks', 'Limits'],
  kind: 'number',
  default: 0,
  ...over,
});
const turn = field({ unit: 'seconds', default: 7200, minimum: 60, maximum: 86_400, integer: true });
const secret = field({ kind: 'secret', default: false, minimumBytes: 32 });
const installed = field({
  default: '',
  unset: 'The number from its installation',
  consequence: { when: 'lowered', text: 'Turns above it finish first.' },
});
const provider = field({
  kind: 'choice',
  default: 'smtp',
  choices: [
    { value: 'smtp', label: 'SMTP' },
    { value: '', label: 'Not set' },
  ],
});

describe('a value in words', () => {
  it.each<[SettingField, SettingValue, string, string]>([
    [turn, 14_400, '4 hours', '4 hours'],
    [field({ zero: 'No limit' }), 0, 'No limit', 'no limit'],
    [field({}), 0, '0', '0'],
    [field({ kind: 'boolean' }), true, 'On', 'on'],
    [provider, 'smtp', 'SMTP', 'SMTP'],
    [provider, 'relay', 'relay', 'relay'],
    [field({ kind: 'text' }), '', 'Not set', 'not set'],
    [field({ kind: 'list' }), ['main', 'develop'], 'main, develop', 'main, develop'],
    [field({ kind: 'list' }), [], 'Not set', 'not set'],
    [secret, true, 'Set', 'set'],
    [installed, 12, '12', '12'],
    [installed, '', 'The number from its installation', 'the number from its installation'],
  ])('of %j: %j', (of, value, words, line) => {
    expect(valueInWords(of, value)).toBe(words);
    expect(valueInLine(of, value)).toBe(line);
  });

  it('names the default only where the value differs and the default says something', () => {
    expect(defaultInLine(turn, 14_400)).toBe('Default 2 hours');
    expect(defaultInLine(turn, 7200)).toBeNull();
    expect(defaultInLine(field({ kind: 'boolean', default: false }), true)).toBe('Default off');
    expect(defaultInLine(field({ kind: 'text', default: '' }), 'x')).toBeNull();
    expect(defaultInLine(secret, true)).toBeNull();
    expect(defaultInLine(installed, 12)).toBeNull();
    expect(defaultInLine(installed, '')).toBe('The number from its installation');
  });
});

describe('what is allowed', () => {
  it('is said in the unit a person reads', () => {
    expect(allowedInWords(turn)).toBe('1 minute to 1 day');
    expect(allowedInWords(field({ minimum: 1 }))).toBe('At least 1');
    expect(allowedInWords(secret)).toBe('At least 32 bytes');
    expect(allowedInWords(field({ kind: 'longText', maximumLength: 50_000 }))).toBe(
      'At most 50,000 characters',
    );
    // A short text has a limit that nobody meets, which would only be read for nothing.
    expect(allowedInWords(field({ kind: 'text', maximumLength: 4096 }))).toBeNull();
  });

  it('refuses the rest, counting characters as the server does', () => {
    expect(refusalOf(turn, 30)).toBe('Between 1 minute and 1 day.');
    expect(refusalOf(turn, 61.5)).toBe('Enter a whole number.');
    expect(refusalOf(turn, Number.NaN)).toBe('Enter a number.');
    expect(refusalOf(turn, 3600)).toBeNull();
    expect(refusalOf(secret, 'short')).toBe('At least 32 bytes.');
    expect(refusalOf(secret, 'é'.repeat(16))).toBeNull();
    const terms = field({ kind: 'longText', maximumLength: 1000 });
    expect(refusalOf(terms, '\u{1F600}'.repeat(1000))).toBeNull();
    expect(refusalOf(terms, `${'\u{1F600}'.repeat(1000)}.`)).toBe('At most 1,000 characters.');
    // The default is always allowed, and so is an empty text.
    expect(refusalOf(turn, null)).toBeNull();
    expect(refusalOf(secret, '')).toBeNull();
  });
});

describe('a change', () => {
  const own: Saved = { value: 8, everyServer: 8, own: true };
  const follows: Saved = { value: 8, everyServer: 8 };

  it.each<[string, SettingField, Saved, SettingValue | null, boolean]>([
    ['another value', turn, { value: 7200 }, 3600, true],
    ['the same value', turn, { value: 7200 }, 7200, false],
    ['the default, which it has', turn, { value: 7200 }, null, false],
    ['the default, which it has not', turn, { value: 3600 }, null, true],
    ['a server giving up its own value, though it is the same', field({}), own, null, true],
    ['a server giving up a value that it has not', field({}), follows, null, false],
    ['a server keeping its own value', field({}), own, 8, false],
    ['a server making the shared value its own', field({}), follows, 8, true],
    ['an open and empty secret', secret, { value: true }, '', false],
    ['a new secret', secret, { value: true }, 'new', true],
    ['removing a secret', secret, { value: true }, null, true],
    ['removing a secret there is not', secret, { value: false }, null, false],
    ['a number where there was none', installed, { value: '' }, 12, true],
    ['no number, where there is none', installed, { value: '' }, null, false],
    ['no number any more', installed, { value: 12 }, null, true],
    ['the same entries', field({ kind: 'list' }), { value: ['a'] }, ['a'], false],
    [
      'the same entries in another order',
      field({ kind: 'list' }),
      { value: ['a', 'b'] },
      ['b', 'a'],
      true,
    ],
  ])('%s', (_name, of, saved, draft, expected) => {
    expect(isChange(of, saved, draft)).toBe(expected);
  });

  it('has its consequence only where it says so', () => {
    const change = (from: SettingValue, to: SettingValue | null) => ({
      document: 'settings',
      key: 'one',
      from,
      to,
    });
    const lowered = field({ consequence: { when: 'lowered', text: 'Stopped.' } });
    expect(hasConsequence(lowered, change(8, 4), 4)).toBe(true);
    expect(hasConsequence(lowered, change(8, 9), 9)).toBe(false);
    // Whichever of the two is not known here may be the higher one.
    expect(hasConsequence(installed, change(8, null), '')).toBe(true);
    expect(hasConsequence(installed, change('', 8), 8)).toBe(true);
    const inUse = { ...installed, usedWithout: 2 };
    expect(hasConsequence(inUse, change('', 3), 3)).toBe(false);
    expect(hasConsequence(inUse, change('', 1), 1)).toBe(true);
    expect(hasConsequence(inUse, change(8, null), '')).toBe(true);
    const off = field({ kind: 'boolean', consequence: { when: { to: false }, text: 'Off.' } });
    expect(hasConsequence(off, change(true, false), false)).toBe(true);
    expect(hasConsequence(off, change(false, true), true)).toBe(false);
    // A server may take as its own what it has already.
    expect(hasConsequence(off, change(false, false), false)).toBe(false);
    const issuer = field({ kind: 'text', consequence: { when: 'changed', count: 'links' } });
    expect(hasConsequence(issuer, change('a', 'b'), 'b')).toBe(true);
    expect(hasConsequence(issuer, change('a', ''), '')).toBe(false);
    expect(hasConsequence(issuer, change('', 'b'), 'b')).toBe(false);
    const key = { ...secret, consequence: { when: 'changed', text: 'Again.' } } as SettingField;
    expect(hasConsequence(key, change(true, 'new'), 'new')).toBe(true);
    expect(hasConsequence(key, change(false, 'new'), 'new')).toBe(false);
    const address = field({ kind: 'text', consequence: { when: 'set', count: 'accounts' } });
    expect(hasConsequence(address, change('', 'b'), 'b')).toBe(true);
    expect(hasConsequence(address, change('a', 'b'), 'b')).toBe(true);
    expect(hasConsequence(address, change('a', null), '')).toBe(false);
    const added = { ...secret, consequence: { when: 'set', text: 'Used.' } } as SettingField;
    expect(hasConsequence(added, change(false, 'new'), 'new')).toBe(true);
    expect(hasConsequence(added, change(true, null), false)).toBe(false);
    expect(hasConsequence(field({}), change(8, 4), 4)).toBe(false);
  });
});

it('says how long ago somebody else saved', () => {
  const now = Date.parse('2026-12-10T12:00:00Z');
  expect(agoInWords('2026-12-10T11:59:30Z', now)).toBe('just now');
  expect(agoInWords('2026-12-10T11:58:00Z', now)).toBe('2 minutes ago');
  expect(agoInWords('2026-12-10T10:59:00Z', now)).toBe('1 hour ago');
  expect(agoInWords('2026-12-08T11:00:00Z', now)).toBe('2 days ago');
  expect(agoInWords('2026-12-03T12:00:01Z', now)).toBe('6 days ago');
  // After a week the day, which is the next one far east of Greenwich.
  expect(agoInWords('2026-12-01T12:00:00Z', now)).toMatch(/^[12] Dec$/);
});
