import { describe, expect, it } from 'vitest';

import { changeCountLabel } from './changeCount';

describe('changeCountLabel', () => {
  it('gives a count under 1,000 as it is', () => {
    expect(changeCountLabel(1, 'en')).toBe('1');
    expect(changeCountLabel(999, 'en')).toBe('999');
    expect(changeCountLabel(999, 'zh-Hans')).toBe('999');
  });

  // A workspace whose Git lists generated files can count thousands: the badge
  // says about how many and that there are more, and its tooltip the number.
  it('rounds thousands down to two figures, with a plus when it rounded something off', () => {
    expect(changeCountLabel(2464, 'en')).toBe('2.4K+');
    expect(changeCountLabel(1000, 'en')).toBe('1K');
    expect(changeCountLabel(1001, 'en')).toBe('1K+');
    expect(changeCountLabel(1100, 'en')).toBe('1.1K');
    expect(changeCountLabel(9999, 'en')).toBe('9.9K+');
    expect(changeCountLabel(12_345, 'en')).toBe('12K+');
    expect(changeCountLabel(123_456, 'en')).toBe('120K+');
  });

  it('writes the rounded count in Chinese numbers, whose compact form starts at 万', () => {
    expect(changeCountLabel(2464, 'zh-Hans')).toBe('2400+');
    expect(changeCountLabel(1000, 'zh-Hans')).toBe('1000');
    expect(changeCountLabel(12_345, 'zh-Hans')).toBe('1.2万+');
  });
});
