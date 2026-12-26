import { act } from '@testing-library/react';
import { expect, vi } from 'vitest';

let arrival = Promise.resolve();
let arrive = () => {};
let lose = () => {};

/** The Chinese dictionary's chunk, which arrives, or fails to, when a test says so. */
export const chunk = {
  requests: 0,
  hold() {
    arrival = new Promise<void>((resolve, reject) => {
      arrive = resolve;
      lose = () => reject(new Error('Loading chunk failed: temporary network error'));
    });
    vi.doMock('@/lib/i18n/dictionaries/zh-CN-core', async (importOriginal) => {
      chunk.requests += 1;
      await arrival;
      return importOriginal();
    });
  },
  // The provider asked for the chunk before the test did, so once the test's own wait on that
  // request returns, the provider has acted on it.
  deliver: () =>
    act(async () => {
      arrive();
      await (await import('@/lib/i18n/translate')).loadCoreDictionary('zh-CN');
    }),
  fail: () =>
    act(async () => {
      lose();
      const { loadCoreDictionary } = await import('@/lib/i18n/translate');
      await expect(loadCoreDictionary('zh-CN')).rejects.toThrow();
    }),
};
