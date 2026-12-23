import { describe, expect, it } from 'vitest';

import {
  formatBytes,
  formatCpu,
  formatDuration,
  formatTokens,
  rounded,
  trim,
} from './metricFormat';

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
    expect(formatDuration(0)).toBe('0ms');
    expect(formatDuration(40_100)).toBe('40.1s');
    // Just under a second is no "1000ms".
    expect(formatDuration(999.4)).toBe('999ms');
    expect(formatDuration(999.6)).toBe('1s');
    expect(formatDuration(65_000)).toBe('1m 5s');
    expect(formatDuration(null)).toBeNull();
    expect(formatDuration(Number.NaN)).toBeNull();
    expect(formatDuration(-1)).toBeNull();
  });
});

describe('formatTokens', () => {
  it('writes thousands, millions and billions with one decimal at most', () => {
    for (const [value, expected] of [
      [0, '0'],
      [999, '999'],
      [1000, '1K'],
      [9_907, '9.9K'],
      [523_300, '523.3K'],
      [5_800_000, '5.8M'],
      [2_400_000_000, '2.4B'],
    ] as const) {
      expect.soft(formatTokens(value), String(value)).toBe(expected);
    }
  });

  it('keeps one decimal at every size, where the old bar dropped it from 100K up', () => {
    expect(formatTokens(384_800)).toBe('384.8K');
    expect(formatTokens(123_456_789)).toBe('123.5M');
  });

  it('chooses the unit after rounding, so a count never reads 1000K', () => {
    expect(formatTokens(999_499)).toBe('999.5K');
    expect(formatTokens(999_950)).toBe('1M');
    expect(formatTokens(999.6)).toBe('1K');
  });

  it('writes uppercase K, M and B', () => {
    expect(formatTokens(60_000)).toBe('60K');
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

describe('formatters', () => {
  it('reads durations the way a person would say them', () => {
    expect(formatDuration(420)).toBe('420ms');
    expect(formatDuration(4_200)).toBe('4.2s');
    expect(formatDuration(42_000)).toBe('42s');
    expect(formatDuration(125_000)).toBe('2m 5s');
  });

  it('refuses to render a number it was not given', () => {
    expect(formatDuration(null)).toBeNull();
    expect(formatDuration(undefined)).toBeNull();
    expect(formatBytes(null)).toBeNull();
    expect(formatCpu(null)).toBeNull();
  });

  it('scales bytes and cpu time to a readable unit', () => {
    expect(formatBytes(1024)).toBe('1KB');
    expect(formatBytes(1_288_490_188)).toBe('1.2GB');
    expect(formatCpu(18_200_000)).toBe('18.2s');
  });

  it('carries rounding across the unit boundary rather than printing past it', () => {
    // Just under a gigabyte, which rounds to 1024MB before it climbs.
    expect(formatBytes(1_073_741_823)).toBe('1GB');
    // Just under a minute, which rounds to 60 seconds before it becomes one.
    expect(formatDuration(59_960)).toBe('1m');
    expect(formatDuration(119_600)).toBe('2m');
  });
});
