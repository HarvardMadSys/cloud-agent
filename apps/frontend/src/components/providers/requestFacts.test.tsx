// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';
import { endSession, getSessionUser, type SessionUserApi } from '@/lib/api/session';
import { saveAccountLocale } from '@/lib/api/accountSelf';
import { pinAccount } from '@/lib/api/client';
import { markLocaleChoice, readLocaleChoice } from '@/lib/i18n/locales';
import type { RequestFacts } from './requestFacts';
import { Providers } from '@/app/Providers';
import { useAuth, useLocale } from './index';

// The root layout's payload names the account of the request that fetched it. The router may keep a
// payload and use it again, so what it names must count for one document load alone.

vi.mock('@/lib/api/session', () => ({ getSessionUser: vi.fn(), endSession: vi.fn() }));
vi.mock('@/lib/api/accountSelf', () => ({
  saveAccountLocale: vi.fn(async (locale: string) => ({ locale, chosen_at: null })),
}));

const account = (id: string, locale: string): SessionUserApi => ({
  id,
  agent_access: { allowed: true, permissions: ['agent.use'] },
  identity: {
    label: id,
    locale,
    email: null,
    email_verified: false,
    login_name: null,
    phone: null,
    has_password: true,
    identity_verified: false,
    user_name: null,
  },
});
const ALICE = account('alice', 'zh-CN');
const BOB = account('bob', 'en');

/** What the server put in the page for Alice's request, new objects each time it is read. */
const alicesPage = (): RequestFacts => ({
  sessionCookie: true,
  user: { ...ALICE },
  locale: 'zh-CN',
  strings: { 'common.loading': '加载中…' },
});

const seen: (string | null)[] = [];
function Probe() {
  const { state, logout } = useAuth();
  const { requestedLocale } = useLocale();
  seen.push(state.user?.id ?? null);
  return (
    <>
      <output data-testid="user">{state.loading ? 'loading' : (state.user?.id ?? 'none')}</output>
      <output data-testid="locale">{requestedLocale}</output>
      <button type="button" onClick={() => void logout()}>
        Sign out
      </button>
    </>
  );
}

const page = (facts: RequestFacts, children: ReactNode = <Probe />) => (
  <Providers siteConfig={NEUTRAL_SITE_CONFIG} {...facts}>
    {children}
  </Providers>
);
const user = () => screen.getByTestId('user').textContent;
const locale = () => screen.getByTestId('locale').textContent;

async function openAsAlice() {
  vi.mocked(getSessionUser).mockResolvedValue(ALICE);
  const view = render(page(alicesPage()));
  expect(user()).toBe('alice');
  await act(async () => {});
  return view;
}

beforeEach(() => {
  seen.length = 0;
  vi.clearAllMocks();
  vi.mocked(endSession).mockResolvedValue(undefined);
});
afterEach(() => {
  cleanup();
  pinAccount(null);
  localStorage.clear();
  document.cookie = 'agents_locale=; Path=/; Max-Age=0';
});

describe('the browser’s own read of the session the server named', () => {
  // Opened in this browser's language, or in another that the browser's own then replaces.
  it.each(['zh-CN', 'en'] as const)(
    'stores no other account’s language, from %s',
    async (opened) => {
      localStorage.setItem('agents.locale', 'zh-CN');
      markLocaleChoice({ chosenAt: '2026-10-29T10:00:00.000Z', owner: 'bob', stored: true });
      const unset = () => ({ ...ALICE, identity: { ...ALICE.identity!, locale: null } });
      vi.mocked(getSessionUser).mockResolvedValue(unset());
      render(page({ ...alicesPage(), user: unset(), locale: opened }));
      await waitFor(() => expect(getSessionUser).toHaveBeenCalledTimes(1));
      await act(async () => {});

      expect(user()).toBe('alice');
      expect(locale()).toBe('zh-CN');
      expect(saveAccountLocale).not.toHaveBeenCalled();
      expect(readLocaleChoice().owner).toBe('bob');
    },
  );
});

describe('a root payload used again after the account changed', () => {
  it('does not sign the reader back in after they signed out', async () => {
    const view = await openAsAlice();
    vi.mocked(getSessionUser).mockResolvedValue(null);
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    await waitFor(() => expect(user()).toBe('none'));

    seen.length = 0;
    view.rerender(page(alicesPage()));
    await act(async () => {});

    expect(user()).toBe('none');
    expect(seen).not.toContain('alice');
  });

  it('does not bring back an account whose session ended', async () => {
    vi.mocked(getSessionUser).mockResolvedValue(null);
    const view = render(page(alicesPage()));
    await waitFor(() => expect(user()).toBe('none'));

    seen.length = 0;
    view.rerender(page(alicesPage()));
    await act(async () => {});

    expect(user()).toBe('none');
    expect(seen).not.toContain('alice');
  });

  it('does not put the earlier account or its language over the one switched to', async () => {
    const view = await openAsAlice();
    vi.mocked(getSessionUser).mockResolvedValue(BOB);
    vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 60_000);
    act(() => void window.dispatchEvent(new Event('focus')));
    await waitFor(() => expect(user()).toBe('bob'));
    vi.restoreAllMocks();
    await waitFor(() => expect(locale()).toBe('en'));

    seen.length = 0;
    view.rerender(page(alicesPage()));
    await act(async () => {});

    expect(user()).toBe('bob');
    expect(locale()).toBe('en');
    expect(seen).not.toContain('alice');
  });

  it('asks for the session when the tree is mounted again, as after an error', async () => {
    const view = await openAsAlice();
    view.unmount();
    localStorage.clear();
    let answer!: (user: SessionUserApi) => void;
    vi.mocked(getSessionUser).mockReturnValue(new Promise((resolve) => (answer = resolve)));

    seen.length = 0;
    render(page(alicesPage()));
    expect(user()).toBe('loading');
    await act(async () => answer(BOB));

    expect(user()).toBe('bob');
    expect(seen).not.toContain('alice');
  });
});
