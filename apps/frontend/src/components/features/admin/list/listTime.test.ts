import { describe, expect, it } from 'vitest';

import { inTimeZone } from '@/test/timeZone';

import { clockTime, fullDay, fullMoment, listDay, listTime } from './listTime';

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

  it.each([
    ['2026-09-30T04:00:00Z', '30 Sep 2026'],
    ['2026-09-30T04:00:00.001Z', '30 Sep 2026, 00:00'],
    ['2026-12-28T14:12:00Z', '28 Dec 2026, 09:12'],
  ])('%s in full is %s', (value, words) => {
    expect(fullMoment(value)).toBe(words);
    expect(words.startsWith(fullDay(new Date(value)))).toBe(true);
  });

  it('is only the clock today, inside a sentence', () => {
    expect(clockTime('2026-12-28T14:12:00Z', now)).toBe('09:12');
    expect(clockTime('2026-12-27T14:12:00Z', now)).toBe('Yesterday, 09:12');
  });

  it.each([
    ['2026-12-28T14:12:00Z', '今天 09:12', '09:12'],
    ['2026-12-28T04:59:00Z', '昨天 23:59', '昨天 23:59'],
    ['2026-12-27T04:59:00Z', '12月26日 23:59', '12月26日 23:59'],
    ['2025-12-28T14:12:00Z', '2025年12月28日 09:12', '2025年12月28日 09:12'],
    ['not a time', '不可用', '不可用'],
  ])('%s in Chinese is %s, and %s inside a sentence', (value, words, inside) => {
    const chinese = { locale: 'zh-CN', unavailable: '不可用' } as const;
    expect(listTime(value, now, chinese)).toBe(words);
    expect(clockTime(value, now, chinese)).toBe(inside);
  });

  it('gives a day its year when that is another one', () => {
    expect(listDay(new Date(2026, 10, 1), now)).toBe('1 Nov');
    expect(listDay(new Date(2025, 10, 1), now)).toBe('1 Nov 2025');
  });
});
