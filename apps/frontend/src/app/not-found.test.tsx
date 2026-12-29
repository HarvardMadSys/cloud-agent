// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';

import NotFound from './not-found';

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('page not found', () => {
  it('says so and links back to tasks', async () => {
    render(<NotFound />);
    expect(await screen.findByRole('heading', { name: 'Page not found' })).toBeVisible();
    expect(screen.getByRole('link', { name: 'Go to tasks' })).toHaveAttribute('href', '/');
    expect(screen.getByRole('button', { name: 'Play with Nimbo' })).toHaveAttribute(
      'data-mood',
      'stormy',
    );
  });

  it('speaks the reader’s language', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <NotFound />
      </LocaleProvider>,
    );
    expect(await screen.findByRole('heading', { name: '未找到页面' })).toBeVisible();
    expect(screen.getByRole('link', { name: '前往任务' })).toHaveAttribute('href', '/');
  });
});
