import { describe, expect, it } from 'vitest';

import { inTimeZone } from '@/test/timeZone';

import { clockTime, listDay, listTime } from './listTime';

describe('the time of a row, in New York', () => {
  inTimeZone('America/New_York');
  // 20:30 on the 28th there.
  const now = Date.parse('2026-12-29T01:30:00Z');

  it.each([
    ['2026-12-28T14:12:00Z', 'Today, 09:12'],
    ['2026-12-28T04:59:00Z', 'Yesterday, 23:59'],
    ['2026-12-27T05:00:00Z', 'Yesterday, 00:00'],
    ['2026-12-27T04:59:00Z', '26 Dec, 23:59'],
    ['2025-12-28T14:12:00Z', '28 Dec 2025, 09:12'],
    ['not a time', 'Unavailable'],
    [null, 'Unavailable'],
  ])('%s is %s', (value, words) => {
    expect(listTime(value, now)).toBe(words);
  });

  it('is only the clock today, inside a sentence', () => {
    expect(clockTime('2026-12-28T14:12:00Z', now)).toBe('09:12');
    expect(clockTime('2026-12-27T14:12:00Z', now)).toBe('Yesterday, 09:12');
  });

  it('gives a day its year when that is another one', () => {
    expect(listDay(new Date(2026, 10, 1), now)).toBe('1 Nov');
    expect(listDay(new Date(2025, 10, 1), now)).toBe('1 Nov 2025');
  });
});
