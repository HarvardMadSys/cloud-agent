import { describe, expect, it, vi } from 'vitest';
vi.mock('server-only', () => ({}));
import { zhCN } from './dictionaries/zh-CN';
import { openingStrings } from './openingStrings.server';

describe('openingStrings', () => {
  it('sends nothing for English, which every page has', () => {
    expect(openingStrings('en')).toBeUndefined();
  });

  it('sends the frame’s strings as the dictionary has them', () => {
    const sent = openingStrings('zh-CN')!;
    expect(sent['composer.heading']).toBe(zhCN['composer.heading']);
    for (const [key, text] of Object.entries(sent)) {
      expect(text).toBe(zhCN[key as keyof typeof zhCN]);
    }
  });
});
