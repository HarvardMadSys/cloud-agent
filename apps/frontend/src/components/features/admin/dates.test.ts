import { describe, expect, it, onTestFinished, vi } from 'vitest';

import { inTimeZone } from '@/test/timeZone';

import {
  clockTime,
  dateTime,
  fullDay,
  fullMoment,
  listDay,
  listTime,
  timeTitle,
  utcClock,
  utcDayName,
  utcTime,
  windowTitle,
} from './dates';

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

  it('is in full in Chinese', () => {
    expect(fullMoment('2026-09-30T04:00:00Z', 'zh-CN')).toBe('2026年9月30日');
    expect(fullMoment('2026-12-28T14:12:00Z', 'zh-CN')).toBe('2026年12月28日 09:12');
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

  it.each([
    ['2027-01-05', '2026-12-29T04:59:00Z', '28 Dec'],
    ['2026-12-28', '2025-11-01T04:00:00Z', '1 Nov 2025'],
    // Just less than six months before, and six months before, in the same year or another.
    ['2026-12-28', '2026-06-29T04:00:00Z', '29 Jun'],
    ['2026-12-28', '2026-06-29T03:59:00Z', '28 Jun 2026'],
    ['2027-01-05', '2026-07-06T04:00:00Z', '6 Jul'],
    ['2027-01-05', '2026-07-06T03:59:00Z', '5 Jul 2026'],
    // And after, such as the end of a lease.
    ['2026-12-28', '2027-01-03T05:00:00Z', '3 Jan'],
    ['2026-12-28', '2027-06-28T03:59:00Z', '27 Jun'],
    ['2026-12-28', '2027-06-28T04:00:00Z', '28 Jun 2027'],
  ])('on %s, %s is %s', (today, value, words) => {
    const noon = Date.parse(`${today}T12:00:00-05:00`);
    expect(listDay(new Date(value), noon)).toBe(words);
    expect(listTime(value, noon)).toMatch(new RegExp(`^${words}, `));
    expect(clockTime(value, noon)).toMatch(new RegExp(`^${words}, `));
  });

  it('names no two days alike without their year', () => {
    // Four years have a 29 February, and each day that a shorter month does not have.
    for (let today = new Date(2026, 0, 1, 12); today.getFullYear() < 2030; ) {
      const names = Array.from({ length: 401 }, (_, day) =>
        listDay(
          new Date(today.getFullYear(), today.getMonth(), today.getDate() + day - 200),
          +today,
        ),
      ).filter((name) => !/ \d{4}$/.test(name));
      expect(new Set(names).size, today.toISOString()).toBe(names.length);
      expect(names.length, today.toISOString()).toBeGreaterThan(360);
      today = new Date(today.getFullYear(), today.getMonth(), today.getDate() + 1, 12);
    }
  });

  it('is in full where it is a fact or on hover, also last week', () => {
    vi.useFakeTimers({ toFake: ['Date'], now: Date.parse('2027-01-05T12:00:00Z') });
    onTestFinished(() => void vi.useRealTimers());
    const lastWeek = '2026-12-28T14:12:00Z';
    expect(listTime(lastWeek)).toBe('28 Dec, 09:12');
    expect(listTime(lastWeek, undefined, { locale: 'zh-CN', unavailable: '' })).toBe(
      '12月28日 09:12',
    );
    expect(dateTime(lastWeek)).toBe('28 Dec 2026, 09:12');
    expect(utcTime(lastWeek)).toBe('28 Dec 2026, 14:12 UTC');
    expect(timeTitle(lastWeek)).toMatch(/^28 Dec 2026, 09:12:00 EST\n28 Dec 2026, /);
    expect(fullDay(new Date(lastWeek))).toBe('28 Dec 2026');
  });
});

describe('a moment', () => {
  inTimeZone('America/New_York');
  const moment = '2026-12-29T04:46:12Z';

  it('is said in full, with its clock also at midnight', () => {
    expect(dateTime(moment)).toBe('28 Dec 2026, 23:46');
    expect(dateTime('2026-12-28T05:00:00Z')).toBe('28 Dec 2026, 00:00');
    expect(dateTime(moment, { seconds: true })).toBe('28 Dec 2026, 23:46:12');
    expect(dateTime(moment, { zone: true })).toBe('28 Dec 2026, 23:46 EST');
    expect(dateTime(moment, { locale: 'zh-CN' })).toBe('2026年12月28日 23:46');
    expect(dateTime(null)).toBe('Unavailable');
  });

  it.each([
    '2026-12-29T04:46:12Z',
    '2026-12-29T04:46:12.345678+00:00',
    '2026-12-28T23:46:12-05:00',
  ])('is the same in UTC as %s', (value) => {
    expect(utcTime(value)).toBe('29 Dec 2026, 04:46 UTC');
    expect(utcTime(value, { seconds: true })).toBe('29 Dec 2026, 04:46:12 UTC');
    expect(utcTime(value, { locale: 'zh-CN' })).toBe('2026年12月29日 04:46 UTC');
    expect(utcClock(value)).toBe('04:46');
  });

  it('has its zone and UTC on hover, to the second', () => {
    expect(timeTitle(moment)).toBe('28 Dec 2026, 23:46:12 EST\n29 Dec 2026, 04:46:12 UTC');
    expect(timeTitle('2026-09-28T12:00:00Z')).toMatch(/^28 Sep 2026, 08:00:00 EDT\n/);
  });

  it('has both ends of a window on hover', () => {
    expect(windowTitle({ since: '2026-07-01T04:00:00Z', until: moment })).toBe(
      '1 Jul 2026, 00:00:00 EDT to 28 Dec 2026, 23:46:12 EST\n' +
        '1 Jul 2026, 04:00:00 UTC to 29 Dec 2026, 04:46:12 UTC',
    );
  });

  it.each(['en', 'zh-CN'] as const)('that nobody can read is said so, in %s', (locale) => {
    const broken = 'not a time';
    const at = new Date(broken);
    const said = [
      dateTime(broken, { locale }),
      utcTime(broken, { locale }),
      timeTitle(broken, locale),
      fullMoment(broken, locale),
      fullDay(at, locale),
      listDay(at, undefined, locale),
      utcDayName(broken, { locale }),
      utcClock(broken),
    ];
    expect(new Set(said)).toEqual(new Set(['Unavailable']));
    // Nothing to hover where there is no time at all.
    expect(timeTitle(null, locale)).toBeUndefined();
  });

  it('formats a list with one formatter, not one per row', () => {
    const Native = Intl.DateTimeFormat;
    function make(locale?: Intl.LocalesArgument, options?: Intl.DateTimeFormatOptions) {
      return new Native(locale, options);
    }
    const makes = [
      vi.spyOn(Intl, 'DateTimeFormat').mockImplementation(make as typeof Intl.DateTimeFormat),
      // These make one on every call.
      vi.spyOn(Date.prototype, 'toLocaleString'),
      vi.spyOn(Date.prototype, 'toLocaleDateString'),
    ];
    onTestFinished(() => makes.forEach((spy) => spy.mockRestore()));
    const titles = Array.from({ length: 50 }, () => timeTitle(moment));
    expect(new Set(titles).size).toBe(1);
    expect(makes.reduce((sum, spy) => sum + spy.mock.calls.length, 0)).toBe(1);
  });

  it("follows the viewer's time zone when it changes", async () => {
    expect(timeTitle(moment)).toMatch(/^28 Dec 2026, 23:46:12 EST\n/);
    await Promise.resolve();
    process.env.TZ = 'Asia/Shanghai';
    onTestFinished(() => {
      process.env.TZ = 'America/New_York';
    });
    expect(timeTitle(moment)).toMatch(/^29 Dec 2026, 12:46:12 GMT\+8\n/);
  });
});

describe('a UTC day', () => {
  inTimeZone('America/New_York');

  it('is that of UTC, with its year only when it is far', () => {
    vi.useFakeTimers({ toFake: ['Date'], now: Date.parse('2026-12-30T12:00:00Z') });
    onTestFinished(() => void vi.useRealTimers());
    expect(utcDayName('2026-09-23')).toBe('23 Sep');
    // Still the 22nd in New York.
    expect(utcDayName('2026-09-23T00:30:00Z')).toBe('23 Sep');
    expect(utcDayName(Date.parse('2025-12-31T23:30:00Z'))).toBe('31 Dec 2025');
    expect(utcDayName('2027-01-01')).toBe('1 Jan');
    expect(utcDayName('2025-12-31', { year: 'never' })).toBe('31 Dec');
    expect(utcDayName('2026-09-23', { year: 'always' })).toBe('23 Sep 2026');
    expect(utcDayName('2026-09-23', { locale: 'zh-CN' })).toBe('9月23日');
    expect(utcDayName('2025-09-23', { locale: 'zh-CN' })).toBe('2025年9月23日');
  });
});
