import { describe, expect, it } from 'vitest';

import {
  compactCount,
  formatBinaryBytes,
  formatBytes,
  cpuMs,
  durationTip,
  formatDuration,
  formatFileSize,
  formatTokens,
  rounded,
  runClock,
  trim,
  wholeDuration,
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

  it('goes on in hours and days, in two units and without a zero one', () => {
    const HOUR = 3_600_000;
    for (const [ms, expected] of [
      [HOUR, '1h'],
      [HOUR + 48 * 60_000, '1h 48m'],
      [3 * HOUR, '3h'],
      [24 * HOUR, '1d'],
      [51 * HOUR, '2d 3h'],
      // A clock would not say the minute, or the hour, before it is over.
      [HOUR + 59_000, '1h'],
      [2 * HOUR - 1_000, '1h 59m'],
      [24 * HOUR - 1_000, '23h 59m'],
      [48 * HOUR - 1_000, '1d 23h'],
      // Seconds are rounded as they are below an hour, which can carry to the next unit.
      [HOUR - 400, '1h'],
      [HOUR - 600, '59m 59s'],
      [24 * HOUR - 400, '1d'],
    ] as const) {
      expect(formatDuration(ms), String(ms)).toBe(expected);
    }
  });

  it('is no wider for a day than for an hour', () => {
    const widest = '59m 59s'.length;
    for (let ms = 60_000; ms < 99 * 86_400_000; ms += 1_234_567) {
      expect(formatDuration(ms)!.length).toBeLessThanOrEqual(widest);
    }
  });
});

describe('what formatDuration cuts', () => {
  it('is in the whole of the length, at any length', () => {
    expect(wholeDuration(420)).toBe('420ms');
    expect(wholeDuration(125_000)).toBe('2m 5s');
    expect(wholeDuration(6_490_000)).toBe('1h 48m 10s');
    expect(wholeDuration(7_200_000)).toBe('2h');
    expect(wholeDuration(183_845_000)).toBe('2d 3h 4m 5s');
    expect(wholeDuration(86_430_000)).toBe('1d 30s');
    expect(wholeDuration(null)).toBeNull();
  });

  it('is in the tip, before its other words, and only where something is cut', () => {
    expect(durationTip(6_490_000)).toBe('1h 48m 10s');
    expect(durationTip(6_490_000, 'Tool time')).toBe('1h 48m 10s\nTool time');
    expect(durationTip(6_480_000, 'Tool time')).toBe('Tool time');
    expect(durationTip(125_000)).toBeUndefined();
    expect(durationTip(null, null)).toBeUndefined();
  });
});

describe('runClock', () => {
  it('writes the time in whole seconds', () => {
    expect(runClock(0)).toBe('0s');
    expect(runClock(45_900)).toBe('45s');
    expect(runClock(123_000)).toBe('2m 3s');
    expect(runClock(3_725_000)).toBe('1h 2m');
    // The zero of the seconds keeps its place while they tick; an hour has no zero to keep.
    expect(runClock(120_900)).toBe('2m 0s');
    expect(runClock(3_599_600)).toBe('59m 59s');
    expect(runClock(3 * 3_600_000)).toBe('3h');
    expect(runClock(27 * 3_600_000 + 59_000)).toBe('1d 3h');
    // Whole, the seconds go on ticking, and so does their zero.
    expect(runClock(6_490_900, wholeDuration)).toBe('1h 48m 10s');
    expect(runClock(6_480_000, wholeDuration)).toBe('1h 48m 0s');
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

  it('reads the way the size of a file is written', () => {
    expect(formatFileSize(512)).toBe('512 B');
    expect(formatFileSize(2048)).toBe('2 KB');
    expect(formatFileSize(1_887_436)).toBe('1.8 MB');
    expect(formatFileSize(5 * 1024 * 1024)).toBe('5 MB');
    expect(formatFileSize(20 * 1024 * 1024)).toBe('20 MB');
  });

  it('keeps one decimal at every size, and no zero', () => {
    const mib = 1024 * 1024;
    expect(formatFileSize(150.6 * mib)).toBe('150.6 MB');
    expect(formatBinaryBytes(150.6 * mib)).toBe('150.6 MiB');
    expect(formatBytes(150.6 * mib)).toBe('150.6MB');
    expect(formatBinaryBytes(150 * mib)).toBe('150 MiB');
    expect(formatBinaryBytes(1023.9 * mib)).toBe('1023.9 MiB');
    expect(formatBinaryBytes(1023.96 * mib)).toBe('1 GiB');
  });

  it('names the binary units in Admin', () => {
    expect(formatBinaryBytes(1536)).toBe('1.5 KiB');
    expect(formatBinaryBytes(1_288_490_189)).toBe('1.2 GiB');
    expect(formatBinaryBytes(null)).toBeNull();
    expect(formatBinaryBytes(-1)).toBeNull();
  });

  it.each([
    [1023, '1023 B'],
    [1023 * 1024, '1023 KB'],
    [1024 * 1024 - 1, '1 MB'],
    [5 * 1024 * 1024, '5 MB'],
  ])('writes %i bytes as %s, in the unit of the rounded size', (bytes, expected) => {
    expect(formatFileSize(bytes)).toBe(expected);
    expect(formatBytes(bytes)).toBe(expected.replace(' ', ''));
    expect(formatBinaryBytes(bytes)).toBe(expected.replace(/([KM])B/, '$1iB'));
  });

  it('shortens a count only past ten thousand', () => {
    expect(compactCount(9_907)).toBe('9,907');
    expect(compactCount(22_512)).toBe('22.5K');
    expect(compactCount(87_297_535)).toBe('87.3M');
    expect(compactCount(397_212_004)).toBe('397.2M');
    expect(compactCount(1_234_567)).toBe('1.23M');
    expect(compactCount(1_027_441_902)).toBe('1.03B');
    expect(compactCount(1_200_000)).toBe('1.2M');
    expect(compactCount(3_000_000)).toBe('3M');
    // The unit of the rounded count.
    expect(compactCount(999_960)).toBe('1M');
    expect(compactCount(null)).toBe('—');
    expect(compactCount(-1)).toBe('—');
  });

  it('refuses to render a number it was not given', () => {
    expect(formatDuration(null)).toBeNull();
    expect(formatDuration(undefined)).toBeNull();
    expect(formatBytes(null)).toBeNull();
    expect(cpuMs(null)).toBeNull();
  });

  it('scales bytes and cpu time to a readable unit', () => {
    expect(formatBytes(1024)).toBe('1KB');
    expect(formatBytes(1_288_490_188)).toBe('1.2GB');
    expect(formatDuration(cpuMs(18_200_000))).toBe('18.2s');
  });

  it('carries rounding across the unit boundary rather than printing past it', () => {
    // Just under a gigabyte, which rounds to 1024MB before it climbs.
    expect(formatBytes(1_073_741_823)).toBe('1GB');
    // Just under a minute, which rounds to 60 seconds before it becomes one.
    expect(formatDuration(59_960)).toBe('1m');
    expect(formatDuration(119_600)).toBe('2m');
  });
});

// How the functions that these replaced wrote the same value. None of its digits may be lost.
describe('against the functions they replaced', () => {
  const KIB = 1024;
  const MIB = KIB ** 2;
  const GIB = KIB ** 3;

  /** The figures of a number as it is read: without zeros in front, or at the end of a decimal. */
  const figures = (text: string) => {
    const number = text.replace(/[^\d.]/g, '');
    const shown = number.includes('.') ? number.replace(/\.?0*$/, '') : number;
    return shown.replace('.', '').replace(/^0+/, '').length;
  };

  /** Values a few percent apart, with and without a remainder, and those next to each unit. */
  const upTo = (limit: number, step: number) => {
    const values: number[] = [];
    for (let value = 1; value < limit; value = Math.ceil(value * 1.013)) values.push(value);
    for (let unit = step; unit < limit; unit *= step)
      for (const near of [0.9994, 0.9999, 1, 1.04, 1.5, 10.04, 99.96, 150.6])
        values.push(Math.round(unit * near));
    return values.filter((value) => value < limit);
  };

  const intl = (options: Intl.NumberFormatOptions) => (value: number) =>
    value.toLocaleString('en-US', options);

  it('counts the figures that are read', () => {
    expect(['1.23M', '397.2M', '1.0 MB', '0.5 KB', '0 MB', '1,023 MB'].map(figures)).toEqual([
      3, 4, 1, 1, 0, 4,
    ]);
  });

  it.each([
    ["everyone's Usage page", { maximumFractionDigits: 1 }],
    ["Admin's Usage page", { maximumSignificantDigits: 3 }],
  ])('writes a count with no fewer figures than %s did', (_page, digits) => {
    const old = intl({ notation: 'compact', ...digits });
    const lost = upTo(1e13, 1000)
      .filter((value) => value >= 10_000)
      .map((value) => [old(value), compactCount(value)])
      .filter(([before, now]) => figures(now) < figures(before));
    expect(lost).toEqual([]);
  });

  const unitsOf = (names: string[], value: number, digits: (scaled: number) => string) => {
    const unit = Math.min(
      names.length - 1,
      Math.max(0, Math.floor(Math.log(value) / Math.log(1024))),
    );
    return `${digits(value / 1024 ** unit)} ${names[unit]}`;
  };
  const whole = intl({ maximumFractionDigits: 0 });
  const tenths = intl({ maximumFractionDigits: 1 });
  const BINARY = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];

  it.each<[string, number, (bytes: number) => string, (bytes: number) => string | null]>([
    [
      // The largest unit of a file was the megabyte: "1536.0 MB" is now "1.5 GB".
      'an attached file',
      GIB,
      (bytes) => {
        if (bytes < KIB) return `${bytes} B`;
        const kilobytes = Math.round(bytes / KIB);
        return kilobytes < KIB ? `${kilobytes} KB` : `${(bytes / MIB).toFixed(1)} MB`;
      },
      formatFileSize,
    ],
    [
      'a file in the workspace',
      GIB,
      (bytes) => {
        if (bytes < KIB) return `${bytes} B`;
        const kilobytes = (bytes / KIB).toFixed(1);
        return Number(kilobytes) < KIB ? `${kilobytes} KB` : `${(bytes / MIB).toFixed(1)} MB`;
      },
      formatFileSize,
    ],
    ['a sandbox', 1e16, (bytes) => unitsOf(BINARY, bytes, tenths), formatBinaryBytes],
    [
      'a turn',
      1e16,
      (bytes) => unitsOf(BINARY, bytes, (value) => (value >= 100 ? whole : tenths)(value)),
      formatBinaryBytes,
    ],
    [
      // Its largest unit was the gigabyte.
      'the memory of a container',
      KIB * GIB,
      (bytes) => {
        if (bytes < GIB) return `${whole(bytes / MIB)} MB`;
        const gigabytes = bytes / GIB;
        return `${(gigabytes >= 10 ? whole : tenths)(gigabytes)} GB`;
      },
      formatFileSize,
    ],
  ])('writes the size of %s with no fewer figures', (_subject, limit, old, now) => {
    const lost = upTo(limit, 1024)
      .map((bytes) => [old(bytes), now(bytes) ?? ''])
      .filter(([before, after]) => figures(after) < figures(before))
      // A size that rounds to 1,024 of a unit is one of the next.
      .filter(([before, after]) => !(/^1,024 /.test(before) && /^1 /.test(after)));
    expect(lost).toEqual([]);
  });
});
