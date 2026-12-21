// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup } from '@testing-library/react';
import { hydrateRoot, type Root } from 'react-dom/client';
import { renderToString } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ProtectedRoute } from '@/components/features/auth/ProtectedRoute';
import { Providers } from '@/components/providers';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';
import { getAuthOptions, type AuthOptions } from '@/lib/api/accounts';
import { getSessionUser } from '@/lib/api/session';
import type { Locale } from '@/lib/i18n/locales';
import { signedOutStrings } from '@/lib/i18n/signedOutStrings.server';
import { LandingPage } from './LandingPage';

// The home page as the server renders it for the first request of a visitor
// (#1678), and as the browser then hydrates it. `app/layout.tsx` gives the
// providers what it read from the request; `app/(agents)/layout.tsx` puts the
// page behind `ProtectedRoute` as its signed-out view. This is that tree.

vi.mock('server-only', () => ({}));
vi.mock('@/lib/api/accounts', async (original) => ({
  ...(await original<typeof import('@/lib/api/accounts')>()),
  getAuthOptions: vi.fn(),
}));
vi.mock('@/lib/api/session', () => ({ getSessionUser: vi.fn(), endSession: vi.fn() }));

const OPTIONS: AuthOptions = {
  signup_enabled: true,
  phone_signup_enabled: false,
  email_delivery: true,
  require_email_verification: true,
  phone: { enabled: false, default_country_code: '', allowed_prefixes: [] },
  turnstile_site_key: '',
  terms_url: '',
  terms_text: '',
  setup_required: false,
  max_accounts_per_browser: 5,
};

/** What the layouts render for a request, given what the root layout read from it. */
function page(request: { sessionCookie: boolean; locale?: Locale }) {
  const { sessionCookie, locale } = request;
  return (
    <Providers
      siteConfig={NEUTRAL_SITE_CONFIG}
      sessionCookie={sessionCookie}
      locale={locale}
      strings={locale && signedOutStrings(locale)}
    >
      <ProtectedRoute signedOut={<LandingPage />}>
        <p>The task list</p>
      </ProtectedRoute>
    </Providers>
  );
}

/** The server's HTML for the request, as the browser receives it. */
function serverRender(request: Parameters<typeof page>[0]): HTMLElement {
  const container = document.createElement('div');
  container.innerHTML = renderToString(page(request));
  document.body.append(container);
  return container;
}

let root: Root | undefined;

beforeEach(() => {
  vi.mocked(getAuthOptions).mockReset().mockResolvedValue(OPTIONS);
  // Nobody is signed in; the browser's read of the session says so.
  vi.mocked(getSessionUser).mockReset().mockResolvedValue(null);
  window.localStorage.clear();
});

afterEach(() => {
  act(() => root?.unmount());
  root = undefined;
  cleanup();
  document.body.innerHTML = '';
});

describe('the home page in the server render', () => {
  it('is in the HTML of a request without a session cookie, with its demo left to the browser', () => {
    const html = serverRender({ sessionCookie: false, locale: 'en' });

    const heading = html.querySelector('h1');
    expect(heading).toHaveTextContent('Coding agents, a click away.');
    expect(html.querySelector('a[href="https://cs2680.com"]')).toHaveTextContent('Harvard CS2680');
    expect(html.querySelector('nav a[href="/login"]')).toHaveTextContent('Sign in');
    expect([...html.querySelectorAll('button')].map((button) => button.textContent)).toContain(
      'See it work',
    );
    expect(html.querySelector('footer a[href="/terms"]')).toHaveTextContent('Terms');
    // The sections under the hero are there too.
    expect(html).toHaveTextContent('Eight agents.');
    expect(html).toHaveTextContent('With thanks for the support of');
    // No spinner, no page that needs a session, and no demo: its frame waits empty.
    expect(html.querySelector('.animate-spin')).toBeNull();
    expect(html).not.toHaveTextContent('The task list');
    expect(html.querySelector('[data-demo="window"]')).toBeNull();
    expect(html.querySelector('[role="group"][aria-label*="Cloud Agent"]')).toBeNull();
  });

  it('is not in the HTML of a request that may be signed in', () => {
    const html = serverRender({ sessionCookie: true });

    expect(html.querySelector('.animate-spin')).not.toBeNull();
    expect(html.querySelector('h1')).toBeNull();
    expect(html).not.toHaveTextContent('Coding agents');
    expect(html).not.toHaveTextContent('The task list');
  });

  it('reads in the language the request asks for, with none of its own text in English', () => {
    const html = serverRender({ sessionCookie: false, locale: 'zh-CN' });

    expect(html.querySelector('h1')).toHaveTextContent('编程 Agent，点一下就开工。');
    expect(html.querySelector('a[href="https://cs2680.com"]')).toHaveTextContent('哈佛 CS2680');
    expect(html.querySelector('nav a[href="/login"]')).toHaveTextContent('登录');
    expect(html.querySelector('footer a[href="/terms"]')).toHaveTextContent('服务条款');
    expect(html).not.toHaveTextContent('Coding agents');
    expect(html).not.toHaveTextContent('See it work');
    expect(html).not.toHaveTextContent('Eight agents.');
    expect(html).not.toHaveTextContent('Version:');
  });
});

describe('the server-rendered home page in the browser', () => {
  it('hydrates in place, without a mismatch, and only then draws the demo', async () => {
    const request = { sessionCookie: false, locale: 'en' } as const;
    const html = serverRender(request);
    const heading = html.querySelector('h1');
    const mismatches: unknown[] = [];
    const logged = vi.spyOn(console, 'error').mockImplementation(() => undefined);

    try {
      await act(async () => {
        root = hydrateRoot(html, page(request), {
          onRecoverableError: (error) => mismatches.push(error),
        });
      });
      expect(mismatches).toEqual([]);
      expect(logged).not.toHaveBeenCalled();
    } finally {
      logged.mockRestore();
    }
    // The server's elements were kept, not drawn again.
    expect(html.querySelector('h1')).toBe(heading);
    expect(html.querySelector('[data-demo="window"]')).not.toBeNull();
    // The read of the session found nobody, so the page stays.
    expect(getSessionUser).toHaveBeenCalled();
    expect(html.querySelector('h1')).toHaveTextContent('Coding agents, a click away.');
  });

  it("holds the demo's controls in place, so nothing under them moves when it enters", async () => {
    const request = { sessionCookie: false, locale: 'en' } as const;
    const html = serverRender(request);
    const labels = (cell: Element) =>
      [...cell.querySelectorAll('button')].map((button) => button.textContent);

    // The steps and features as they first show, laid out but not drawn, and
    // out of reach of a pointer, the keyboard and a screen reader.
    const placeholder = html.querySelector('[data-demo="controls-placeholder"]');
    expect(placeholder).not.toBeNull();
    expect(placeholder).toHaveAttribute('aria-hidden', 'true');
    expect(placeholder).toHaveClass('invisible');
    const held = labels(placeholder!);
    expect(held).toHaveLength(5);
    expect(held[0]).toContain('Give it a task');
    expect(held[3]).toContain('Auto-memory');

    await act(async () => {
      root = hydrateRoot(html, page(request));
    });
    // The demo's own controls take the cell, with the same buttons.
    expect(html.querySelector('[data-demo="controls-placeholder"]')).toBeNull();
    const controls = html.querySelector('[data-demo="controls"]');
    expect(controls).not.toBeNull();
    expect(controls!.querySelector('[role="group"][aria-label="Watch a feature"]')).not.toBeNull();
    expect(labels(controls!)).toEqual(held);
  });

  it('hydrates a page the server rendered in Chinese before the Chinese chunk is in', async () => {
    window.localStorage.setItem('agents.locale', 'zh-CN');
    const request = { sessionCookie: false, locale: 'zh-CN' } as const;
    const html = serverRender(request);
    const heading = html.querySelector('h1');
    const mismatches: unknown[] = [];

    await act(async () => {
      root = hydrateRoot(html, page(request), {
        onRecoverableError: (error) => mismatches.push(error),
      });
    });
    expect(mismatches).toEqual([]);
    expect(html.querySelector('h1')).toBe(heading);
    expect(html.querySelector('h1')).toHaveTextContent('编程 Agent，点一下就开工。');
  });
});
