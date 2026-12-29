import { renderToString } from 'react-dom/server';
import { expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { NOT_FOUND_STRINGS } from '@/lib/i18n/notFoundStrings.server';
import { isCoreDictionaryLoaded, loadCoreDictionary } from '@/lib/i18n/translate';
import { PageNotFound } from './PageNotFound';

vi.mock('server-only', () => ({}));

it('is drawn with the strings the server sends as it is with the whole dictionary', async () => {
  const drawn = () =>
    renderToString(
      <LocaleProvider initialLocale="zh-CN" strings={NOT_FOUND_STRINGS['zh-CN']}>
        <PageNotFound />
      </LocaleProvider>,
    );
  expect(isCoreDictionaryLoaded('zh-CN')).toBe(false);
  const sent = drawn();
  await loadCoreDictionary('zh-CN');
  expect(sent).toBe(drawn());
});
