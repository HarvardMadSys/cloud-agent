// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  LOCALE_CHOSEN_AT_KEY,
  LOCALE_OWNER_KEY,
  LOCALE_STORAGE_KEY,
  LOCALE_STORED_KEY,
} from '@/lib/i18n/locales';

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
  document.documentElement.lang = '';
  auth.user = null;
});

async function mount() {
  const { LocaleProvider, useLocale } = await import('./LocaleProvider');
  const { AccountLocaleSync } = await import('./AccountLocaleSync');
  const { loadDictionary } = await import('@/lib/i18n/translate');
  function Probe() {
    const { locale, requestedLocale, settling, setLocale, t } = useLocale();
    return (
      <main data-locale={locale} data-requested={requestedLocale} data-settling={settling}>
        <h1>{t('settings.title')}</h1>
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
    <LocaleProvider>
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

const expectSettling = (settling: boolean) =>
  expect(screen.getByRole('main')).toHaveAttribute('data-settling', String(settling));

describe('LocaleProvider', () => {
  it('starts fetching a stored Chinese as the page loads, before anything mounts', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    await import('./LocaleProvider');
    await vi.waitFor(() => expect(chunk.requests).toBe(1));
  });

  it('never fetches the Chinese for a reader of English', async () => {
    await mount();
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expectShown('en', 'en', 'My Settings', 'en');
    expectSettling(false);
    expect(chunk.requests).toBe(0);
  });

  it('shows a stored Chinese only once its dictionary has loaded', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const page = await mount();
    // Asked for, not yet shown: English text never wears Chinese's `lang`.
    expectShown('en', 'zh-CN', 'My Settings', 'en');
    expectSettling(true);

    await page.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
    expectSettling(false);
  });

  it('stays in English when the dictionary cannot load, and asks again when chosen', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const page = await mount();
    await page.fail();
    expectShown('en', 'zh-CN', 'My Settings', 'en');
    // Never held for good: the page opens in English.
    expectSettling(false);
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe('zh-CN');

    chunk.hold();
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expectShown('en', 'zh-CN', 'My Settings', 'en');
    await page.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
  });

  it('stores a choice at once and shows it once its dictionary has loaded', async () => {
    const page = await mount();
    expectShown('en', 'en', 'My Settings', 'en');

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe('zh-CN');
    expectShown('en', 'zh-CN', 'My Settings', 'en');
    // Only the first resolution holds a page; this one is already open.
    expectSettling(false);
    await page.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');

    // Both dictionaries are here now, so switching is immediate either way.
    fireEvent.click(screen.getByRole('button', { name: 'English' }));
    expectShown('en', 'en', 'My Settings', 'en');
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
  });

  it('keeps a language chosen while an earlier one was still loading', async () => {
    const page = await mount();
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    fireEvent.click(screen.getByRole('button', { name: 'English' }));
    await page.deliver();
    expectShown('en', 'en', 'My Settings', 'en');
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe('en');
  });
});

describe('a sign-in while the Chinese dictionary loads', () => {
  it('applies the account’s language over another account’s choice still loading', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    window.localStorage.setItem(LOCALE_CHOSEN_AT_KEY, '2026-10-29T08:00:00.000Z');
    window.localStorage.setItem(LOCALE_OWNER_KEY, 'other');
    window.localStorage.setItem(LOCALE_STORED_KEY, 'true');
    const page = await mount();
    await page.signIn({
      id: 'B',
      identity: { locale: 'en', locale_chosen_at: '2026-10-29T09:00:00.000Z' },
    });
    expectShown('en', 'en', 'My Settings', 'en');
    // The account's language is on screen, so nothing waits for the old load.
    expectSettling(false);

    // The load the browser's old choice started must not land on top of it.
    await page.deliver();
    expectShown('en', 'en', 'My Settings', 'en');
    expect(api.saveAccountLocale).not.toHaveBeenCalled();
  });

  it('carries a choice made signed out into the account before its strings arrive', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    window.localStorage.setItem(LOCALE_CHOSEN_AT_KEY, '2026-10-29T10:00:00.000Z');
    window.localStorage.setItem(LOCALE_OWNER_KEY, '');
    window.localStorage.setItem(LOCALE_STORED_KEY, 'false');
    const page = await mount();
    await page.signIn({
      id: 'B',
      identity: { locale: 'en', locale_chosen_at: '2026-10-29T09:00:00.000Z' },
    });
    await waitFor(() =>
      expect(api.saveAccountLocale).toHaveBeenCalledWith('zh-CN', '2026-10-29T10:00:00.000Z'),
    );
    expectShown('en', 'zh-CN', 'My Settings', 'en');

    await page.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
    expect(api.saveAccountLocale).toHaveBeenCalledTimes(1);
  });
});
