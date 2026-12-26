import { describe, expect, it, vi } from 'vitest';

import { formatUsd, formatUsdCost } from './money';

async function withGermanDefaultLocale(run: (money: typeof import('./money')) => void) {
  const OriginalNumberFormat = Intl.NumberFormat;
  const originalToLocaleString = Number.prototype.toLocaleString;
  // A locale that groups with a point and writes a decimal comma.
  const numberFormatSpy = vi.spyOn(Intl, 'NumberFormat').mockImplementation(function (
    locales?: Intl.LocalesArgument,
    options?: Intl.NumberFormatOptions,
  ) {
    return new OriginalNumberFormat(locales ?? 'de-DE', options);
  } as unknown as typeof Intl.NumberFormat);
  Number.prototype.toLocaleString = function toLocaleString(locales, options) {
    return originalToLocaleString.call(this, locales ?? 'de-DE', options);
  };
  vi.resetModules();
  try {
    run(await import('./money'));
  } finally {
    Number.prototype.toLocaleString = originalToLocaleString;
    numberFormatSpy.mockRestore();
    vi.resetModules();
  }
}

describe('micro-dollars for reading', () => {
  it('are dollars with two decimals', () => {
    expect(formatUsd(3_200_000)).toBe('$3.20');
    expect(formatUsd(5_000_000)).toBe('$5.00');
    expect(formatUsd(0)).toBe('$0.00');
    expect(formatUsd(10_000)).toBe('$0.01');
    expect(formatUsd(1_234_567_890_000)).toBe('$1,234,567.89');
  });

  it('round to the nearest cent', () => {
    expect(formatUsd(3_194_999)).toBe('$3.19');
    expect(formatUsd(3_195_000)).toBe('$3.20');
    expect(formatUsd(4_999)).toBe('$0.00');
    expect(formatUsd(5_000)).toBe('$0.01');
    expect(formatUsd(999_995_000)).toBe('$1,000.00');
  });

  it('keep every decimal they have, and at least two, when asked to be precise', () => {
    const precise = (microusd: number) => formatUsd(microusd, { precise: true });
    expect(precise(4_200)).toBe('$0.0042');
    expect(precise(2_800_000)).toBe('$2.80');
    expect(precise(150_000)).toBe('$0.15');
    expect(precise(5_000_000)).toBe('$5.00');
    expect(precise(0)).toBe('$0.00');
    expect(precise(1)).toBe('$0.000001');
    expect(precise(1_250_042)).toBe('$1.250042');
    expect(precise(1_005_000)).toBe('$1.005');
    expect(precise(1_000_000_000_000)).toBe('$1,000,000.00');
  });

  it('read the same whatever the reader’s locale', async () => {
    await withGermanDefaultLocale((money) => {
      expect(new Intl.NumberFormat().format(1234.5)).toBe('1.234,5');
      expect((1234.5).toLocaleString()).toBe('1.234,5');
      expect(money.formatUsd(1_234_500_000)).toBe('$1,234.50');
      expect(money.formatUsd(1_234_500_000, { precise: true })).toBe('$1,234.50');
    });
  });

  it('say so for an amount below zero, and read as unknown for what is not a number', () => {
    expect(formatUsd(-1_200_000)).toBe('-$1.20');
    expect(formatUsd(-1_200_000, { precise: true })).toBe('-$1.20');
    expect(formatUsd(-4_000)).toBe('$0.00');
    expect(formatUsd(Number.NaN)).toBe('—');
    expect(formatUsd(Number.POSITIVE_INFINITY, { precise: true })).toBe('—');
  });
});

describe('a cost in a column of costs', () => {
  it('has exactly four decimals, so a column of them lines up', () => {
    expect(formatUsdCost(3_301_000)).toBe('$3.3010');
    expect(formatUsdCost(4_999_100)).toBe('$4.9991');
    expect(formatUsdCost(4_200)).toBe('$0.0042');
    expect(formatUsdCost(0)).toBe('$0.0000');
    expect(formatUsdCost(1_234_500_000)).toBe('$1,234.5000');
    expect(formatUsdCost(1_000_000_000_000)).toBe('$1,000,000.0000');
  });

  it('rounds half up to the nearest ten-thousandth of a dollar', () => {
    expect(formatUsdCost(116_250)).toBe('$0.1163');
    expect(formatUsdCost(116_249)).toBe('$0.1162');
    expect(formatUsdCost(1_250_042)).toBe('$1.2500');
    expect(formatUsdCost(999_950)).toBe('$1.0000');
    expect(formatUsdCost(50)).toBe('$0.0001');
    expect(formatUsdCost(149)).toBe('$0.0001');
    expect(formatUsdCost(150)).toBe('$0.0002');
  });

  it('reads as less than its last place, never as nothing, while it is something', () => {
    expect(formatUsdCost(1)).toBe('<$0.0001');
    expect(formatUsdCost(49)).toBe('<$0.0001');
  });

  it('reads the same whatever the reader’s locale', async () => {
    await withGermanDefaultLocale((money) => {
      expect(new Intl.NumberFormat().format(1234.5)).toBe('1.234,5');
      expect((1234.5).toLocaleString()).toBe('1.234,5');
      expect(money.formatUsdCost(1_234_500_000)).toBe('$1,234.5000');
    });
  });

  it('says so for an amount below zero, and reads as unknown for what is not a number', () => {
    expect(formatUsdCost(-1_200_000)).toBe('-$1.2000');
    expect(formatUsdCost(-40)).toBe('$0.0000');
    expect(formatUsdCost(Number.NaN)).toBe('—');
  });
});
