// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// A Select's menu and a SuggestionInput's list are portalled out of their page,
// so they say the page's language themselves: their options are the page's
// words, in the language the page marks around the field. A Select's own words
// (its search box, "no results") are the interface's.

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState, type ReactNode } from 'react';
import { afterEach, beforeAll, describe, expect, it } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';

import { openSelect } from './__tests__/select';
import { Select } from './Select';
import type { SelectItem } from './selectModel';
import { SuggestionInput } from './SuggestionInput';

const FRUIT: SelectItem[] = Array.from({ length: 12 }, (_, index) => ({
  value: `fruit-${index}`,
  label: `Fruit ${index}`,
}));

function Fruit() {
  const [value, setValue] = useState('fruit-0');
  return <Select aria-label="Fruit" value={value} onValueChange={setValue} options={FRUIT} />;
}

function Model() {
  const [value, setValue] = useState('');
  return (
    <SuggestionInput
      aria-label="Model"
      value={value}
      suggestions={['model-one', 'model-two']}
      onChange={(event) => setValue(event.target.value)}
    />
  );
}

function langOf(element: Element): string | null | undefined {
  return element.closest('[lang]')?.getAttribute('lang');
}

beforeAll(async () => {
  // Chinese loads on demand, and the last test reads it at once.
  await loadDictionary('zh-CN');
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  document.documentElement.removeAttribute('lang');
});

describe.each([
  // An English page in a Chinese interface, as the admin console's English pages are.
  ['en', 'zh-Hans'],
  // A page in Chinese inside an English document.
  ['zh-Hans', 'en'],
])('opened from a page marked %s, in a document marked %s', (page, documentLang) => {
  it('a Select’s options are in the page’s language', () => {
    document.documentElement.lang = documentLang;
    render(
      <div lang={page}>
        <Fruit />
      </div>,
    );
    const listbox = openSelect(screen.getByRole('combobox', { name: 'Fruit' }));
    expect(langOf(within(listbox).getByRole('option', { name: 'Fruit 1' }))).toBe(page);
  });

  it('a SuggestionInput’s suggestions are in the page’s language', () => {
    document.documentElement.lang = documentLang;
    render(
      <div lang={page}>
        <Model />
      </div>,
    );
    fireEvent.click(screen.getByRole('combobox', { name: 'Model' }));
    const listbox = screen.getByRole('listbox');
    expect(langOf(within(listbox).getByRole('option', { name: 'model-one' }))).toBe(page);
  });
});

it.each([
  ['on an English page', (field: ReactNode) => <div lang="en">{field}</div>],
  [
    // Its menu opens inside the dialog, and so inside the dialog's language.
    'in an English dialog',
    (field: ReactNode) => (
      <div role="dialog" aria-label="Edit" aria-modal="true" lang="en">
        {field}
      </div>
    ),
  ],
])('keeps a Select’s own words in the interface’s language %s', async (_where, around) => {
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  render(<LocaleProvider>{around(<Fruit />)}</LocaleProvider>);
  const listbox = openSelect(screen.getByRole('combobox', { name: 'Fruit' }));
  const search = await screen.findByRole('combobox', { name: '搜索…' });
  expect(langOf(search)).toBe('zh-Hans');
  fireEvent.change(search, { target: { value: 'kiwi' } });
  expect(langOf(within(listbox).getByText('没有匹配的选项'))).toBe('zh-Hans');
  expect(langOf(listbox)).toBe('en');
});
