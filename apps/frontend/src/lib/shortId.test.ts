import { describe, expect, it } from 'vitest';

import { shortId } from './shortId';

describe('shortId', () => {
  it('keeps the end of a long id, where accounts made together differ', () => {
    // Two accounts imported in the same batch: their ids share the time at the start.
    const first = '01M8KVSB4Q2N7X1C9D3F5G8W9Y';
    const second = '01M8KVSBZZZZZZZZZZZZZK0000';
    expect(shortId(first)).toBe('…5G8W9Y');
    expect(shortId(second)).toBe('…ZK0000');
    expect(shortId(first)).not.toBe(shortId(second));
  });

  it('shows a short id whole', () => {
    expect(shortId('u-1')).toBe('u-1');
    expect(shortId('0123456789')).toBe('0123456789');
    expect(shortId('0123456789A')).toBe('…56789A');
  });
});
