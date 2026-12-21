// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// A reader of another language waits on the spinner until that language is
// on screen, so the page never opens in English first; a reader of English
// never waits for it, and a language chosen once the page is open changes it
// in place.

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useEffect, useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';

const SIGNED_IN = { isAuthenticated: true, loading: false, user: { id: 'reader' } };
const SIGNED_OUT = { isAuthenticated: false, loading: false, user: null };
const auth = vi.hoisted(() => ({ state: {} as Record<string, unknown>, noSessionCookie: false }));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({
    state: auth.state,
    refreshUser: vi.fn(),
    noSessionCookie: auth.noSessionCookie,
  }),
}));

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
  auth.state = SIGNED_IN;
  auth.noSessionCookie = false;
});
afterEach(() => {
  cleanup();
  vi.doUnmock('@/lib/i18n/dictionaries/zh-CN');
  window.localStorage.clear();
});

async function mount({ signedOut = false, fakeTimers = false } = {}) {
  const { LocaleProvider, SETTLE_LIMIT_MS, useLocale } =
    await import('@/components/providers/LocaleProvider');
  const { ProtectedRoute } = await import('./ProtectedRoute');
  const { loadDictionary } = await import('@/lib/i18n/translate');
  // Every heading the page or the signed-out view ever rendered, in order.
  const seen: string[] = [];
  let mounts = 0;
  function Page() {
    const { t, setLocale } = useLocale();
    const [draft, setDraft] = useState('');
    useEffect(() => {
      mounts += 1;
    }, []);
    seen.push(t('settings.title'));
    return (
      <main>
        <h1>{t('settings.title')}</h1>
        <input aria-label="Draft" value={draft} onChange={(e) => setDraft(e.target.value)} />
        <button type="button" onClick={() => setLocale('zh-CN')}>
          简体中文
        </button>
      </main>
    );
  }
  function Home() {
    const { t } = useLocale();
    seen.push(t('account.login'));
    return <h1>{t('account.login')}</h1>;
  }
  // Only the provider's own timer is faked, once the modules are in.
  if (fakeTimers) vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
  render(
    <LocaleProvider>
      <ProtectedRoute signedOut={signedOut ? <Home /> : undefined}>
        <Page />
      </ProtectedRoute>
    </LocaleProvider>,
  );
  return {
    seen,
    limit: SETTLE_LIMIT_MS,
    mounts: () => mounts,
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

const spinner = () => document.querySelector('.animate-spin');

describe('ProtectedRoute and the reader’s language', () => {
  it('opens it in Chinese once the dictionary loads, never in English first', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const page = await mount();
    await page.deliver();
    expect(spinner()).toBeNull();
    expect(screen.getByRole('heading')).toHaveTextContent('我的设置');
    expect(new Set(page.seen)).toEqual(new Set(['我的设置']));
  });

  it('opens it in English when the dictionary cannot load', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const page = await mount();
    await page.fail();
    expect(spinner()).toBeNull();
    expect(screen.getByRole('heading')).toHaveTextContent('My settings');
  });

  it('keeps the page, and what was typed, when a language is chosen after it opens', async () => {
    const page = await mount();
    fireEvent.change(screen.getByLabelText('Draft'), { target: { value: 'half a prompt' } });

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    // Still loading: the open page stays, in English, rather than the spinner.
    expect(spinner()).toBeNull();
    expect(screen.getByRole('heading')).toHaveTextContent('My settings');

    await page.deliver();
    expect(screen.getByRole('heading')).toHaveTextContent('我的设置');
    expect(screen.getByLabelText('Draft')).toHaveValue('half a prompt');
    expect(page.mounts()).toBe(1);
  });

  it('holds the signed-out view as well', async () => {
    auth.state = SIGNED_OUT;
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const page = await mount({ signedOut: true });
    expect(spinner()).toBeInTheDocument();
    expect(page.seen).toEqual([]);

    await page.deliver();
    expect(screen.getByRole('heading')).toHaveTextContent('登录');
    expect(new Set(page.seen)).toEqual(new Set(['登录']));
  });

  // With no session cookie the signed-out view need not wait for the session
  // read (#1678), but it still waits for the reader's language.
  it('holds the signed-out view of a request with no session cookie for the language too', async () => {
    auth.state = { isAuthenticated: false, loading: true, user: null };
    auth.noSessionCookie = true;
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const page = await mount({ signedOut: true });
    expect(spinner()).toBeInTheDocument();
    expect(page.seen).toEqual([]);

    await page.deliver();
    expect(screen.getByRole('heading')).toHaveTextContent('登录');
    expect(new Set(page.seen)).toEqual(new Set(['登录']));
  });

  it('shows a reader of English that signed-out view while the session is still being read', async () => {
    auth.state = { isAuthenticated: false, loading: true, user: null };
    auth.noSessionCookie = true;
    const page = await mount({ signedOut: true });
    expect(spinner()).toBeNull();
    expect(screen.getByRole('heading')).toHaveTextContent('Sign in');
    expect(chunk.requests).toBe(0);
    expect(page.seen.length).toBeGreaterThan(0);
  });
});

// Every signed-in page opens through this gate, so what it says when it cannot
// open one (an outage, a deployment set up wrong) is the whole page.
describe('what the gate says when it cannot open the page', () => {
  afterEach(() => {
    window.history.replaceState(null, '', '/');
  });

  it.each([
    ['unavailable', 'Agent 暂时不可用', '暂时无法确认你的访问权限，请稍后重试。', 'button', '重试'],
  ] as const)(
    'explains the %s failure in Chinese',
    async (error, heading, reason, control, name) => {
      auth.state = { ...SIGNED_OUT, error };
      window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
      const page = await mount();
      await page.deliver();
      expect(screen.getByRole('heading')).toHaveTextContent(heading);
      expect(screen.getByRole('alert')).toHaveTextContent(reason);
      if (control) expect(screen.getByRole(control, { name })).toBeInTheDocument();
      expect(page.seen).toEqual([]);
    },
  );

  it('says in Chinese that this deployment cannot sign anyone in', async () => {
    auth.state = SIGNED_OUT;
    window.history.replaceState(null, '', '/settings?sign_in_error=unavailable');
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const page = await mount();
    await page.deliver();
    expect(screen.getByRole('heading')).toHaveTextContent('无法登录');
    expect(screen.getByRole('alert')).toHaveTextContent('此部署尚未配置登录。');
    expect(screen.getByRole('link', { name: '管理员设置' })).toHaveAttribute('href', '/setup');
  });
});

describe('the limit on the hold', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('opens the page in English when the dictionary hangs, and switches it in place when it lands', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const page = await mount({ fakeTimers: true });
    await act(async () => {
      vi.advanceTimersByTime(page.limit - 1);
    });
    expect(spinner()).toBeInTheDocument();
    await act(async () => {
      vi.advanceTimersByTime(1);
    });
    expect(spinner()).toBeNull();
    expect(screen.getByRole('heading')).toHaveTextContent('My settings');
    fireEvent.change(screen.getByLabelText('Draft'), { target: { value: 'half a prompt' } });

    await page.deliver();
    expect(spinner()).toBeNull();
    expect(screen.getByRole('heading')).toHaveTextContent('我的设置');
    expect(screen.getByLabelText('Draft')).toHaveValue('half a prompt');
    expect(page.mounts()).toBe(1);
  });

  it('leaves no timer behind once the language arrives in time', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const page = await mount({ fakeTimers: true });
    expect(vi.getTimerCount()).toBe(1);
    await page.deliver();
    expect(screen.getByRole('heading')).toHaveTextContent('我的设置');
    expect(vi.getTimerCount()).toBe(0);
  });

  it('starts no timer for a reader of English', async () => {
    await mount({ fakeTimers: true });
    expect(spinner()).toBeNull();
    expect(screen.getByRole('heading')).toHaveTextContent('My settings');
    expect(vi.getTimerCount()).toBe(0);
    expect(chunk.requests).toBe(0);
  });
});
