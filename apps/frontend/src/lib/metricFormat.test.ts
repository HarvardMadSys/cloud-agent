import { describe, expect, it } from 'vitest';

import { formatDuration, formatTokenEstimate, formatTokens, rounded, trim } from './metricFormat';

describe('rounded', () => {
  it('keeps one decimal below 100 and none from 100 up', () => {
    expect(rounded(18.24)).toBe(18.2);
    expect(rounded(99.94)).toBe(99.9);
    expect(rounded(99.96)).toBe(100);
    expect(rounded(100.4)).toBe(100);
    expect(rounded(1023.6)).toBe(1024);
  });
});

describe('trim', () => {
  it('prints the rounded value with one decimal at most and no trailing ".0"', () => {
    expect(trim(18.24)).toBe('18.2');
    expect(trim(18.04)).toBe('18');
    expect(trim(59.96)).toBe('60');
    expect(trim(1023.6)).toBe('1024');
    expect(trim(0)).toBe('0');
  });
});

describe('formatDuration', () => {
  it('formats a span and reports a missing one as null', () => {
    expect(formatDuration(130_000)).toBe('2m 10s');
    expect(formatDuration(30_000)).toBe('30s');
    expect(formatDuration(200)).toBe('200ms');
    expect(formatDuration(null)).toBeNull();
  });
});

describe('formatTokens', () => {
  it.each([
    [0, '0'],
    [812, '812'],
    [999, '999'],
    [1000, '1k'],
    [9_907, '9.9k'],
    [59_400, '59.4k'],
    [89_700, '89.7k'],
    [150_000, '150k'],
    // The audit's three readings of one input count, written one way.
    [523_300, '523.3k'],
    [5_800_000, '5.8M'],
    [2_400_000_000, '2.4B'],
  ])('writes %i as %s', (value, expected) => {
    expect(formatTokens(value)).toBe(expected);
  });

  it('keeps one decimal at every size, where the old bar dropped it from 100k up', () => {
    expect(formatTokens(384_800)).toBe('384.8k');
    expect(formatTokens(123_456_789)).toBe('123.5M');
  });

  it('chooses the unit after rounding, so a count never reads 1000k', () => {
    expect(formatTokens(999_499)).toBe('999.5k');
    expect(formatTokens(999_950)).toBe('1M');
    expect(formatTokens(999.6)).toBe('1k');
  });

  it('writes lowercase k and uppercase M and B', () => {
    expect(formatTokens(60_000)).toBe('60k');
    expect(formatTokens(60_000_000)).toBe('60M');
    expect(formatTokens(60_000_000_000)).toBe('60B');
  });

  it('answers a dash for a count nobody reported, never 0', () => {
    expect(formatTokens(null)).toBe('—');
    expect(formatTokens(undefined)).toBe('—');
    expect(formatTokens(Number.NaN)).toBe('—');
    expect(formatTokens(-1)).toBe('—');
  });
});

describe('formatTokenEstimate', () => {
  it('marks an estimate, in the same format as a reported count', () => {
    expect(formatTokenEstimate(59_400)).toBe('≈59.4k');
    expect(formatTokenEstimate(400)).toBe('≈400');
  });

  it('leaves the dash for a missing count unmarked', () => {
    expect(formatTokenEstimate(null)).toBe('—');
  });
});
