// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY, type Locale } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { CardInfo } from './CardInfo';

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

describe('CardInfo', () => {
  it.each<[Locale, string, string]>([
    ['en', 'About Trend', 'Areas. Stored text'],
    ['zh-CN', '关于Trend', 'Areas：Stored text'],
  ])('separates a term from its note as %s does', async (locale, label, text) => {
    await loadDictionary(locale);
    window.localStorage.setItem(LOCALE_STORAGE_KEY, locale);
    render(
      <LocaleProvider>
        <CardInfo card="Trend" notes={[{ term: 'Areas', text: 'Stored text' }]} />
      </LocaleProvider>,
    );
    fireEvent.click(await screen.findByRole('button', { name: label }));
    expect(screen.getByRole('listitem').textContent).toBe(text);
  });
});
