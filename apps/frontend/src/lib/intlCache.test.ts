import { describe, expect, it } from 'vitest';

import {
  cachedDateTimeFormat,
  cachedListFormat,
  cachedNumberFormat,
  cachedRelativeTimeFormat,
} from './intlCache';

describe('intlCache', () => {
  it('reuses Intl.NumberFormat instances by locale and key', () => {
    const first = cachedNumberFormat('en-US', 'compact', {
      notation: 'compact',
      maximumFractionDigits: 1,
    });
    const second = cachedNumberFormat('en-US', 'compact', {
      notation: 'compact',
      maximumFractionDigits: 1,
    });
    const otherLocale = cachedNumberFormat('zh-CN', 'compact', {
      notation: 'compact',
      maximumFractionDigits: 1,
    });
    expect(second).toBe(first);
    expect(otherLocale).not.toBe(first);
    expect(first.format(2400)).toBe('2.4K');
  });

  it('keeps explicit-timezone DateTimeFormat instances across microtasks', async () => {
    const first = cachedDateTimeFormat('en-US', 'utcShortDay', {
      month: 'short',
      day: 'numeric',
      timeZone: 'UTC',
    });
    await Promise.resolve();
    const second = cachedDateTimeFormat('en-US', 'utcShortDay', {
      month: 'short',
      day: 'numeric',
      timeZone: 'UTC',
    });
    expect(second).toBe(first);
    expect(first.format(Date.UTC(2026, 9, 9))).toBe('Oct 9');
  });

  it('reuses local-timezone DateTimeFormat within one microtask and clears it afterwards', async () => {
    const first = cachedDateTimeFormat('en-US', 'localTest', {
      hour: 'numeric',
      minute: '2-digit',
    });
    const sameTask = cachedDateTimeFormat('en-US', 'localTest', {
      hour: 'numeric',
      minute: '2-digit',
    });
    expect(sameTask).toBe(first);
    await Promise.resolve();
    const nextTask = cachedDateTimeFormat('en-US', 'localTest', {
      hour: 'numeric',
      minute: '2-digit',
    });
    expect(nextTask).not.toBe(first);
  });

  it('reuses RelativeTimeFormat and ListFormat instances by locale and key', () => {
    const relA = cachedRelativeTimeFormat('en', 'always', { numeric: 'always' });
    const relB = cachedRelativeTimeFormat('en', 'always', { numeric: 'always' });
    expect(relB).toBe(relA);
    expect(relA.format(-3, 'hour')).toBe('3 hours ago');

    const listA = cachedListFormat('en', 'conj', { type: 'conjunction' });
    const listB = cachedListFormat('en', 'conj', { type: 'conjunction' });
    expect(listB).toBe(listA);
    expect(listA.format(['a', 'b', 'c'])).toBe('a, b, and c');
  });
});
