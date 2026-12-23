import { describe, expect, it } from 'vitest';

import { cutText, promptTitle } from './cutText';

describe('cutText', () => {
  it('cuts at the limit, and before an emoji the limit falls inside', () => {
    expect(cutText('abc', 3)).toBe('abc');
    expect(cutText('abcd', 3)).toBe('abc');
    expect(cutText('ab😀', 4)).toBe('ab😀');
    expect(cutText('ab😀', 3)).toBe('ab');
    expect(cutText('a😀b', 3)).toBe('a😀');
  });
});

describe('promptTitle', () => {
  it('is the first line, cut at 80 characters', () => {
    expect(promptTitle('Fix the tests\nThey fail.')).toBe('Fix the tests');
    expect(promptTitle(`${'x'.repeat(79)}😀`)).toBe('x'.repeat(79));
  });
});
