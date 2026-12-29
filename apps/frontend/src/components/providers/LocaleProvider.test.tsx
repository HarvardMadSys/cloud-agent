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
import { chunk } from '@/test/dictionaryChunk';

const auth = vi.hoisted(() => ({ user: null as Record<string, unknown> | null }));
const api = vi.hoisted(() => ({ saveAccountLocale: vi.fn() }));
vi.mock('./AuthProvider', () => ({ useAuth: () => ({ state: { user: auth.user } }) }));
vi.mock('@/lib/api/accountSelf', () => ({ saveAccountLocale: api.saveAccountLocale }));

beforeEach(() => {
  vi.resetModules();
  chunk.requests = 0;
  chunk.hold();
  api.saveAccountLocale.mockImplementation(async (locale: string, chosenAt?: string) => ({
    locale,
    chosen_at: chosenAt ?? null,
  }));
});
afterEach(() => {
  cleanup();
  vi.doUnmock('@/lib/i18n/dictionaries/zh-CN-core');
  vi.doUnmock('@/lib/i18n/dictionaries/zh-CN-admin');
  api.saveAccountLocale.mockReset();
  window.localStorage.clear();
  window.history.replaceState(null, '', '/');
  document.cookie = `${LOCALE_COOKIE}=; Path=/; Max-Age=0`;
  document.documentElement.lang = '';
  auth.user = null;
});

/** What the server rendered the page with, for a request without a session cookie. */
interface ServerRender {
  initialLocale?: Locale;
  strings?: Partial<Dictionary>;
  frameOnly?: boolean;
}

async function mount(server: ServerRender = {}) {
  const { LocaleProvider, useLocale } = await import('./LocaleProvider');
  const { AccountLocaleSync } = await import('./AccountLocaleSync');
  function Probe() {
    const { locale, requestedLocale, settling, setLocale, t } = useLocale();
    return (
      <main data-locale={locale} data-requested={requestedLocale} data-settling={settling}>
        <h1>{t('settings.title')}</h1>
        <p data-testid="unseeded">{t('settings.language.title')}</p>
        <button type="button" onClick={() => setLocale('zh-CN')}>
          简体中文
        </button>
        <button type="button" onClick={() => setLocale('en')}>
          English
        </button>
      </main>
    );
  }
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
    await mount();
    // Asked for, not yet shown: English text never wears Chinese's `lang`.
    expectShown('en', 'zh-CN', 'My settings', 'en');
    expectSettling(true);

    await chunk.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
    expectSettling(false);
  });

  it('stays in English when the dictionary cannot load, and asks again when chosen', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    await mount();
    await chunk.fail();
    expectShown('en', 'zh-CN', 'My settings', 'en');
    expectSettling(false);
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe('zh-CN');

    chunk.hold();
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expectShown('en', 'zh-CN', 'My settings', 'en');
    await chunk.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
  });

  it('stores a choice at once and shows it once its dictionary has loaded', async () => {
    await mount();
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expectShown('en', 'en', 'My settings', 'en');
    expectSettling(false);
    expect(chunk.requests).toBe(0);

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe('zh-CN');
    expectShown('en', 'zh-CN', 'My settings', 'en');
    // Only the first resolution holds a page; this one is already open.
    expectSettling(false);
    await chunk.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');

    fireEvent.click(screen.getByRole('button', { name: 'English' }));
    expectShown('en', 'en', 'My settings', 'en');
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
  });

  it('keeps a language chosen while an earlier one was still loading', async () => {
    await mount();
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    fireEvent.click(screen.getByRole('button', { name: 'English' }));
    await chunk.deliver();
    expectShown('en', 'en', 'My settings', 'en');
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe('en');
  });

  it('does not fetch the admin Chinese chunk until an admin route requests it', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    let adminRequests = 0;
    vi.doMock('@/lib/i18n/dictionaries/zh-CN-admin', async (importOriginal) => {
      adminRequests += 1;
      return importOriginal();
    });
    await import('@/lib/i18n/dictionaries/accountAdmin');
    const { LocaleProvider, useAdminDictionary, useLocale } = await import('./LocaleProvider');
    function UserProbe() {
      const { t } = useLocale();
      return <p data-testid="admin-key">{t('adminAccounts.tool.policy')}</p>;
    }
    function AdminProbe() {
      useAdminDictionary();
      return <UserProbe />;
    }
    const view = render(
      <LocaleProvider>
        <UserProbe />
      </LocaleProvider>,
    );
    await chunk.deliver();
    expect(adminRequests).toBe(0);
    expect(screen.getByTestId('admin-key')).toHaveTextContent('Sign-up rules');

    view.rerender(
      <LocaleProvider>
        <AdminProbe />
      </LocaleProvider>,
    );
    await waitFor(() => expect(screen.getByTestId('admin-key')).toHaveTextContent('注册规则'));
    expect(adminRequests).toBe(1);
  });

  it('holds settling on admin routes until both core and admin Chinese chunks arrive', async () => {
    window.history.replaceState(null, '', '/admin/users');
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    let deliverAdmin!: () => void;
    const adminArrival = new Promise<void>((resolve) => {
      deliverAdmin = resolve;
    });
    vi.doMock('@/lib/i18n/dictionaries/zh-CN-admin', async (importOriginal) => {
      await adminArrival;
      return importOriginal();
    });
    await import('@/lib/i18n/dictionaries/accountAdmin');
    await mount();

    await chunk.deliver();
    expectShown('en', 'zh-CN', 'My settings', 'en');
    expectSettling(true);

    await act(async () => {
      deliverAdmin();
      await (await import('@/lib/i18n/translate')).loadAdminDictionary('zh-CN');
    });
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
    expectSettling(false);
  });

  it('stops requiring the admin Chinese chunk after leaving an admin route', async () => {
    let adminRequests = 0;
    vi.doMock('@/lib/i18n/dictionaries/zh-CN-admin', async (importOriginal) => {
      adminRequests += 1;
      return importOriginal();
    });
    const { LocaleProvider, useAdminDictionary, useLocale } = await import('./LocaleProvider');
    function Controls() {
      const { locale, requestedLocale, setLocale, t } = useLocale();
      return (
        <main data-locale={locale} data-requested={requestedLocale}>
          <h1>{t('settings.title')}</h1>
          <button type="button" onClick={() => setLocale('zh-CN')}>
            简体中文
          </button>
        </main>
      );
    }
    function AdminRoute() {
      useAdminDictionary();
      return <Controls />;
    }

    window.history.replaceState(null, '', '/admin/users');
    const view = render(
      <LocaleProvider>
        <AdminRoute />
      </LocaleProvider>,
    );
    expect(adminRequests).toBe(0);

    // Leave admin while still in English, then switch to Chinese on a regular page.
    window.history.replaceState(null, '', '/settings');
    view.rerender(
      <LocaleProvider>
        <Controls />
      </LocaleProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    await chunk.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
    expect(adminRequests).toBe(0);
  });

  it('applies core Chinese when the admin chunk fails, and updates admin strings on retry', async () => {
    window.history.replaceState(null, '', '/admin/users');
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    let failAdmin = true;
    vi.doMock('@/lib/i18n/dictionaries/zh-CN-admin', async (importOriginal) => {
      if (failAdmin) throw new Error('Loading admin chunk failed');
      return importOriginal();
    });
    await import('@/lib/i18n/dictionaries/accountAdmin');
    const { LocaleProvider, useAdminDictionary, useLocale } = await import('./LocaleProvider');
    function AdminProbe({ showAdmin }: { showAdmin: boolean }) {
      const { locale, requestedLocale, settling, t } = useLocale();
      return (
        <main data-locale={locale} data-requested={requestedLocale} data-settling={settling}>
          <h1>{t('settings.title')}</h1>
          <p data-testid="admin-key">{t('adminAccounts.tool.policy')}</p>
          {showAdmin ? <AdminConsumer /> : null}
        </main>
      );
    }
    function AdminConsumer() {
      useAdminDictionary();
      return null;
    }

    const view = render(
      <LocaleProvider>
        <AdminProbe showAdmin={false} />
      </LocaleProvider>,
    );
    await chunk.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
    expectSettling(false);
    expect(screen.getByTestId('admin-key')).toHaveTextContent('Sign-up rules');

    // A later admin mount retries the admin chunk and applies the admin translations in place.
    failAdmin = false;
    view.rerender(
      <LocaleProvider>
        <AdminProbe showAdmin />
      </LocaleProvider>,
    );
    await waitFor(() => expect(screen.getByTestId('admin-key')).toHaveTextContent('注册规则'));
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
  });
});

describe('a sign-in while the Chinese dictionary loads', () => {
  it('applies the account’s language over another account’s choice still loading', async () => {
    writeStoredLocale('zh-CN');
    markLocaleChoice({ chosenAt: '2026-10-29T08:00:00.000Z', owner: 'other', stored: true });
    const page = await mount();
    await page.signIn({
      id: 'B',
      identity: { locale: 'en', locale_chosen_at: '2026-10-29T09:00:00.000Z' },
    });
    expectShown('en', 'en', 'My settings', 'en');
    expectSettling(false);

    // The load the browser's old choice started must not land on top of it.
    await chunk.deliver();
    expectShown('en', 'en', 'My settings', 'en');
    expect(api.saveAccountLocale).not.toHaveBeenCalled();
  });

  it('carries a choice made signed out into the account before its strings arrive', async () => {
    writeStoredLocale('zh-CN');
    markLocaleChoice({ chosenAt: '2026-10-29T10:00:00.000Z', owner: '', stored: false });
    const page = await mount();
    await page.signIn({
      id: 'B',
      identity: { locale: 'en', locale_chosen_at: '2026-10-29T09:00:00.000Z' },
    });
    await waitFor(() =>
      expect(api.saveAccountLocale).toHaveBeenCalledWith('zh-CN', '2026-10-29T10:00:00.000Z'),
    );
    expectShown('en', 'zh-CN', 'My settings', 'en');

    await chunk.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
    expect(api.saveAccountLocale).toHaveBeenCalledTimes(1);
  });
});

describe('a page the server rendered in its language', () => {
  it('opens in Chinese at once with the strings sent, and in full once the chunk is in', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    await mount({ initialLocale: 'zh-CN', strings: { 'settings.title': '我的设置' } });
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
    expectSettling(false);
    expect(screen.getByTestId('unseeded')).toHaveTextContent('Language');

    await chunk.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
    expect(screen.getByTestId('unseeded')).toHaveTextContent('语言');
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
    await mount({ initialLocale: 'en' });
    expectShown('en', 'zh-CN', 'My settings', 'en');
    expectSettling(false);
    expect(localeCookie()).toBe('zh-CN');

    await chunk.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
  });

  it('keeps the cookie the server reads equal to the stored choice', async () => {
    // A cookie with no stored choice behind it is removed, so the server
    // negotiates from Accept-Language as the browser does from its own list.
    document.cookie = `${LOCALE_COOKIE}=zh-CN; Path=/`;
    await mount();
    expect(localeCookie()).toBeUndefined();

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(localeCookie()).toBe('zh-CN');
    await chunk.deliver();
    fireEvent.click(screen.getByRole('button', { name: 'English' }));
    expect(localeCookie()).toBe('en');
  });
});

describe('a page the server opened with a signed-in reader’s frame', () => {
  const frame: ServerRender = {
    initialLocale: 'zh-CN',
    strings: { 'settings.title': '我的设置' },
    frameOnly: true,
  };

  it('shows the frame in Chinese at once, and holds the page until the dictionary is in', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    await mount(frame);
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
    expectSettling(true);

    await chunk.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
    expect(screen.getByTestId('unseeded')).toHaveTextContent('语言');
    expectSettling(false);
  });

  it('opens the page in English throughout when the dictionary cannot load', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    await mount(frame);
    await chunk.fail();
    expectShown('en', 'zh-CN', 'My settings', 'en');
    expectSettling(false);
  });

  it('keeps the account’s language in a browser with no choice of its own', async () => {
    // jsdom's own list is English, so only the server's answer names Chinese.
    auth.user = { id: 'acct', identity: { locale: 'zh-CN' } };
    await mount(frame);
    await chunk.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe('zh-CN');
    expect(localeCookie()).toBe('zh-CN');
    expect(api.saveAccountLocale).not.toHaveBeenCalled();
  });

  it('follows the choice stored here, not the frame’s, when the cookie was lost', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    markLocaleChoice({ chosenAt: '2026-10-29T10:00:05.000Z', owner: 'acct', stored: false });
    auth.user = {
      id: 'acct',
      identity: { locale: 'en', locale_chosen_at: '2026-10-29T10:00:00.000Z' },
    };
    await mount({ initialLocale: 'en', frameOnly: true });
    expectSettling(true);
    await chunk.deliver();
    expectShown('zh-CN', 'zh-CN', '我的设置', 'zh-Hans');
    expect(api.saveAccountLocale).toHaveBeenCalledWith('zh-CN', '2026-10-29T10:00:05.000Z');
  });
});
