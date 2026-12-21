// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  LOCALE_COOKIE,
  LOCALE_STORAGE_KEY,
  markLocaleChoice,
  writeStoredLocale,
  type Locale,
} from '@/lib/i18n/locales';
import type { Dictionary } from '@/lib/i18n/translate';

const auth = vi.hoisted(() => ({ user: null as Record<string, unknown> | null }));
const api = vi.hoisted(() => ({ saveAccountLocale: vi.fn() }));
vi.mock('./AuthProvider', () => ({ useAuth: () => ({ state: { user: auth.user } }) }));
vi.mock('@/lib/api/accountSelf', () => ({ saveAccountLocale: api.saveAccountLocale }));

// The Chinese dictionary is a chunk of its own. Here it arrives, or fails to,
// when a test says so.
const chunk = {
  requests: 0,
  arrival: Promise.resolve(),
  deliver: () => {},
  fail: () => {},
  hold() {
    this.arrival = new Promise<void>((resolve, reject) => {
      this.deliver = resolve;
      this.fail = () => reject(new Error('Loading chunk failed: temporary network error'));
    });
  },
};

beforeEach(() => {
  // A fresh loader for each test, holding only English.
  vi.resetModules();
  vi.doMock('@/lib/i18n/dictionaries/zh-CN', async (importOriginal) => {
    chunk.requests += 1;
    await chunk.arrival;
    return importOriginal();
  });
  chunk.requests = 0;
  chunk.hold();
  api.saveAccountLocale.mockImplementation(async (locale: string, chosenAt?: string) => ({
    locale,
    chosen_at: chosenAt ?? null,
  }));
});
afterEach(() => {
  cleanup();
  vi.doUnmock('@/lib/i18n/dictionaries/zh-CN');
  api.saveAccountLocale.mockReset();
  window.localStorage.clear();
  document.cookie = `${LOCALE_COOKIE}=; Path=/; Max-Age=0`;
  document.documentElement.lang = '';
  auth.user = null;
});

/** What the server rendered the page with, for a request without a session cookie. */
interface ServerRender {
  initialLocale?: Locale;
  strings?: Partial<Dictionary>;
}

async function mount(server: ServerRender = {}) {
  const { LocaleProvider, useLocale } = await import('./LocaleProvider');
  const { AccountLocaleSync } = await import('./AccountLocaleSync');
  const { loadDictionary } = await import('@/lib/i18n/translate');
  function Probe() {
    const { locale, requestedLocale, settling, setLocale, t } = useLocale();
    return (
      <main data-locale={locale} data-requested={requestedLocale} data-settling={settling}>
        <h1>{t('settings.title')}</h1>
        <p data-testid="unseeded">{t('nav.agents')}</p>
        <button type="button" onClick={() => setLocale('zh-CN')}>
          简体中文
        </button>
        <button type="button" onClick={() => setLocale('en')}>
          English
        </button>
      </main>
    );
  }
  // The account sync does nothing until someone signs in.
  const tree = () => (
    <LocaleProvider {...server}>
      <AccountLocaleSync />
      <Probe />
    </LocaleProvider>
  );
  const view = render(tree());
  return {
    signIn: async (user: Record<string, unknown>) => {
      auth.user = user;
      await act(async () => view.rerender(tree()));
    },
    // The provider asked for the chunk before the test did, so by the time the
    // test's own wait on that same request returns, the provider has acted on it.
    deliver: () =>
      act(async () => {
        chunk.deliver();
        await loadDictionary('zh-CN');
      }),
    fail: () =>
      act(async () => {
        chunk.fail();
        await expect(loadDictionary('zh-CN')).rejects.toThrow();
      }),
  };
}

function expectShown(locale: string, requested: string, heading: string, lang: string) {
  expect(screen.getByRole('main')).toHaveAttribute('data-locale', locale);
  expect(screen.getByRole('main')).toHaveAttribute('data-requested', requested);
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(heading);
  expect(document.documentElement).toHaveAttribute('lang', lang);
}

const localeCookie = () =>
  document.cookie
    .split('; ')
    .find((part) => part.startsWith(`${LOCALE_COOKIE}=`))
    ?.slice(LOCALE_COOKIE.length + 1);

const expectSettling = (settling: boolean) =>
  expect(screen.getByRole('main')).toHaveAttribute('data-settling', String(settling));

describe('LocaleProvider', () => {
  it('starts fetching a stored Chinese as the page loads, before anything mounts', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    await import('./LocaleProvider');
    await vi.waitFor(() => expect(chunk.requests).toBe(1));
  });

  it('shows a stored Chinese only once its dictionary has loaded', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const page = await mount();
    // Asked for, not yet shown: English text never wears Chinese's `lang`.
    expectShown('en', 'zh-CN', 'My settings', 'en');
    expectSettling(true);

    await page.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
    expectSettling(false);
  });

  it('stays in English when the dictionary cannot load, and asks again when chosen', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const page = await mount();
    await page.fail();
    expectShown('en', 'zh-CN', 'My settings', 'en');
    // Never held for good: the page opens in English.
    expectSettling(false);
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe('zh-CN');

    chunk.hold();
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expectShown('en', 'zh-CN', 'My settings', 'en');
    await page.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
  });

  it('stores a choice at once and shows it once its dictionary has loaded', async () => {
    const page = await mount();
    // A reader of English never fetches the Chinese.
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expectShown('en', 'en', 'My settings', 'en');
    expectSettling(false);
    expect(chunk.requests).toBe(0);

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe('zh-CN');
    expectShown('en', 'zh-CN', 'My settings', 'en');
    // Only the first resolution holds a page; this one is already open.
    expectSettling(false);
    await page.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');

    // Both dictionaries are here now, so switching is immediate either way.
    fireEvent.click(screen.getByRole('button', { name: 'English' }));
    expectShown('en', 'en', 'My settings', 'en');
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
  });

  it('keeps a language chosen while an earlier one was still loading', async () => {
    const page = await mount();
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    fireEvent.click(screen.getByRole('button', { name: 'English' }));
    await page.deliver();
    expectShown('en', 'en', 'My settings', 'en');
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe('en');
  });
});

describe('a sign-in while the Chinese dictionary loads', () => {
  it('applies the account’s language over another account’s choice still loading', async () => {
    // Another account's stored choice.
    writeStoredLocale('zh-CN', window.localStorage, '2026-10-29T08:00:00.000Z');
    markLocaleChoice({ owner: 'other', stored: true });
    const page = await mount();
    await page.signIn({
      id: 'B',
      identity: { locale: 'en', locale_chosen_at: '2026-10-29T09:00:00.000Z' },
    });
    expectShown('en', 'en', 'My settings', 'en');
    // The account's language is on screen, so nothing waits for the old load.
    expectSettling(false);

    // The load the browser's old choice started must not land on top of it.
    await page.deliver();
    expectShown('en', 'en', 'My settings', 'en');
    expect(api.saveAccountLocale).not.toHaveBeenCalled();
  });

  it('carries a choice made signed out into the account before its strings arrive', async () => {
    // A choice made signed out, nobody's yet.
    writeStoredLocale('zh-CN', window.localStorage, '2026-10-29T10:00:00.000Z');
    const page = await mount();
    await page.signIn({
      id: 'B',
      identity: { locale: 'en', locale_chosen_at: '2026-10-29T09:00:00.000Z' },
    });
    await waitFor(() =>
      expect(api.saveAccountLocale).toHaveBeenCalledWith('zh-CN', '2026-10-29T10:00:00.000Z'),
    );
    expectShown('en', 'zh-CN', 'My settings', 'en');

    await page.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
    expect(api.saveAccountLocale).toHaveBeenCalledTimes(1);
  });
});

describe('a page the server rendered in its language', () => {
  it('opens in Chinese at once with the strings sent, and in full once the chunk is in', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const page = await mount({ initialLocale: 'zh-CN', strings: { 'settings.title': '我的设置' } });
    // What the server rendered, unheld: no English first, no spinner.
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
    expectSettling(false);
    // A string the server did not send reads in English, as it did on the server.
    expect(screen.getByTestId('unseeded')).toHaveTextContent('Tasks');

    await page.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
    expect(screen.getByTestId('unseeded')).toHaveTextContent('任务');
    expectSettling(false);
  });

  it('keeps the strings it was sent to itself, as each request on a server needs', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const { LocaleProvider, useT } = await import('./LocaleProvider');
    function Title() {
      return <h1>{useT()('settings.title')}</h1>;
    }
    // Two pages in one module, as two requests are on one server: only the one
    // the strings were sent with reads them.
    render(
      <>
        <LocaleProvider initialLocale="zh-CN" strings={{ 'settings.title': '我的设置' }}>
          <section aria-label="sent">
            <Title />
          </section>
        </LocaleProvider>
        <LocaleProvider initialLocale="zh-CN">
          <section aria-label="not sent">
            <Title />
          </section>
        </LocaleProvider>
      </>,
    );
    const title = (name: string) =>
      within(screen.getByRole('region', { name })).getByRole('heading');
    expect(title('sent')).toHaveTextContent('我的设置');
    expect(title('not sent')).toHaveTextContent('My settings');
  });

  it('opens in English and changes in place when the browser chose Chinese before the cookie', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const page = await mount({ initialLocale: 'en' });
    expectShown('en', 'zh-CN', 'My settings', 'en');
    expectSettling(false);
    // The server reads the cookie from now on.
    expect(localeCookie()).toBe('zh-CN');

    await page.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
  });

  it('keeps the cookie the server reads equal to the stored choice', async () => {
    // A cookie with no stored choice behind it is removed, so the server
    // negotiates from Accept-Language as the browser does from its own list.
    document.cookie = `${LOCALE_COOKIE}=zh-CN; Path=/`;
    const page = await mount();
    expect(localeCookie()).toBeUndefined();

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(localeCookie()).toBe('zh-CN');
    await page.deliver();
    fireEvent.click(screen.getByRole('button', { name: 'English' }));
    expect(localeCookie()).toBe('en');
  });
});
