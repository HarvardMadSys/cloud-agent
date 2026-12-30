import { describe, expect, it } from 'vitest';

import { amountInWords, amountSizes, storedAmount, typedNumber } from './amounts';

describe('amounts', () => {
  it.each([
    [14_400, 'seconds', '4 hours'],
    [90, 'seconds', '90 seconds'],
    [3600, 'seconds', '1 hour'],
    [1, 'seconds', '1 second'],
    [86_400 * 14, 'seconds', '14 days'],
    [14, 'days', '14 days'],
    [90, 'minutes', '90 minutes'],
    [8192, 'MiB', '8 GiB'],
    [1024 ** 2, 'MiB', '1 TiB'],
    [1536, 'MiB', '1,536 MiB'],
    [5 * 1024 ** 2, 'bytes', '5 MiB'],
    [64, 'KiB', '64 KiB'],
    [1, 'bytes', '1 byte'],
    [4000, 'millicores', '4 cores'],
    [500, 'millicores', '0.5 cores'],
    [1, 'cores', '1 core'],
    [6, 'per hour', '6 per hour'],
    [4096, 'count', '4,096'],
    [39_135, 'port', '39135'],
    [0.5, undefined, '0.5'],
    [0, 'seconds', '0 seconds'],
  ])('says %s %s as %s', (value, unit, words) => {
    expect(amountInWords(value, unit)).toBe(words);
  });

  it('offers no size smaller than the stored one', () => {
    expect(amountSizes('minutes').map(({ name }) => name)).toEqual(['minutes', 'hours', 'days']);
    expect(amountSizes('MiB').map(({ name }) => name)).toEqual(['MiB', 'GiB', 'TiB']);
    expect(amountSizes('count')).toEqual([]);
    expect(amountSizes('port')).toEqual([]);
  });

  it.each([
    ['4', 4],
    [' 4,096 ', 4096],
    ['1,234,567.5', 1_234_567.5],
    ['.5', 0.5],
    ['-3', -3],
    ['', null],
    ['   ', null],
  ])('reads %j as %s', (text, value) => {
    expect(typedNumber(text)).toBe(value);
  });

  it.each(['four', '1,5', '1e3', '0x10', '4 5', '12,34'])('does not read %j', (text) => {
    expect(typedNumber(text)).toBeNaN();
  });

  it('stores a typed fraction exactly', () => {
    expect(storedAmount(0.1, amountSizes('seconds')[2])).toBe(360);
    expect(storedAmount(1.1, amountSizes('seconds')[1])).toBe(66);
  });
});
