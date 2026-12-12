import { describe, expect, it } from 'vitest';

import { setBrowserNumberLocale } from '@/test/browserNumberLocale';

import { ago, number } from './shared';

describe('list row helpers', () => {
  const now = Date.parse('2026-09-28T12:00:00Z');

  it('says how long ago in the few characters a row can afford', () => {
    expect(ago('2026-09-28T11:59:40Z', now)).toBe('just now');
    expect(ago('2026-09-28T11:56:00Z', now)).toBe('4m ago');
    expect(ago('2026-09-28T07:00:00Z', now)).toBe('5h ago');
    expect(ago('2026-09-25T12:00:00Z', now)).toBe('3d ago');
    // Past a week, "days ago" stops meaning much: the UTC date instead.
    expect(ago('2026-09-14T23:30:00Z', now)).toBe('Sep 14');
    expect(ago(null, now)).toBe('Unavailable');
  });

  it('says a count in English, as the words around it are, in a German browser', () => {
    setBrowserNumberLocale('de-DE');
    // What a page that names no language says there.
    expect((1_234_567).toLocaleString()).toBe('1.234.567');
    expect(number(1_234_567)).toBe('1,234,567');
    expect(number(-1_234.5)).toBe('-1,234.5');
  });
});
