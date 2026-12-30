// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { StrictMode, useEffect } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentAccessApi } from '@/lib/api/session';

vi.mock('@/lib/api/session', () => ({ getSessionUser: vi.fn(), endSession: vi.fn() }));
vi.mock('@/lib/api/accountSelf', () => ({ saveAccountLocale: async () => ({ chosen_at: null }) }));

import { Providers } from '@/app/Providers';
import { composerDraftStorageKey } from '@/components/features/agents/composer/useComposerDraft';
import { sideChatKeys } from '@/components/features/agents/conversation/sideChatStorage';
import { peekComposerDraft, rememberReturn } from '@/components/features/agents/githubReturn';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';
import { keepAnnouncementDraft, readAnnouncementDraft } from '@/lib/announcementDraft';
import { endSession, getSessionUser } from '@/lib/api/session';
import { AUTH_EXPIRED_EVENT, fetchWithAuth, pinAccount } from '@/lib/api/client';
import { keepSetupDraft, readSetupDraft } from '@/lib/serverSetupDraft';
import { APIError } from '@/lib/utils/errors';
import { AuthProvider, hasAgentPermission, RETRY_TIMEOUT_MS, useAuth } from './AuthProvider';
import { held } from '@/test/heldRequest';

const getMe = vi.mocked(getSessionUser);

function Consumer() {
  const { state, refreshUser, retrySession, logout } = useAuth();
  return (
    <>
      <button onClick={() => void logout()}>Sign out</button>
      <output data-testid="auth">{JSON.stringify(state)}</output>
      <button onClick={() => void refreshUser()}>Refresh</button>
      <button onClick={() => void retrySession()}>Retry quietly</button>
    </>
  );
}

function current() {
  return JSON.parse(screen.getByTestId('auth').textContent || '{}');
}

beforeEach(() => vi.clearAllMocks());
afterEach(cleanup);

describe('Agent permission validation', () => {
  it('denies malformed or missing decisions', () => {
    for (const decision of [
      undefined,
      null,
      {},
      { allowed: true },
      { allowed: 'true', permissions: ['agent.use'] },
      { allowed: false, permissions: ['agent.use', 'agent.admin'] },
      { allowed: true, permissions: ['agent.admin'] },
      { allowed: true, permissions: ['agent.use', 'agent.use'] },
      { allowed: true, permissions: ['agent.use', 'future.permission'] },
      { allowed: true, permissions: 'agent.use' },
    ]) {
      expect
        .soft(hasAgentPermission(decision as AgentAccessApi, 'agent.use'), JSON.stringify(decision))
        .toBe(false);
      expect
        .soft(
          hasAgentPermission(decision as AgentAccessApi, 'agent.admin'),
          JSON.stringify(decision),
        )
        .toBe(false);
    }
  });

  it('keeps use and administration separate', () => {
    const useOnly: AgentAccessApi = { allowed: true, permissions: ['agent.use'] };
    expect(hasAgentPermission(useOnly, 'agent.use')).toBe(true);
    expect(hasAgentPermission(useOnly, 'agent.admin')).toBe(false);
  });
});

describe('AuthProvider current decision', () => {
  it('keeps an identity response identifiable without granting access', async () => {
    getMe.mockResolvedValue({ id: 'u1' });
    render(
      <AuthProvider>
        <Consumer />
      </AuthProvider>,
    );
    await waitFor(() => expect(current().loading).toBe(false));
    expect(current().isAuthenticated).toBe(true);
    expect(hasAgentPermission(current().user.agent_access, 'agent.admin')).toBe(false);
    expect(hasAgentPermission(current().user.agent_access, 'agent.use')).toBe(false);
  });

  it('replaces granted permissions with a revoked decision on refresh', async () => {
    getMe.mockResolvedValue({
      id: 'u1',

      agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
    });
    render(
      <AuthProvider>
        <Consumer />
      </AuthProvider>,
    );
    await waitFor(() =>
      expect(hasAgentPermission(current().user?.agent_access, 'agent.admin')).toBe(true),
    );
    expect(current().loading).toBe(false);
    expect(current().isAuthenticated).toBe(true);
    getMe.mockResolvedValue({
      id: 'u1',

      agent_access: { allowed: false, permissions: [] },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() =>
      expect(hasAgentPermission(current().user?.agent_access, 'agent.admin')).toBe(false),
    );
    expect(current().isAuthenticated).toBe(true);
    expect(current().user.agent_access.allowed).toBe(false);
  });

  it('does not retain previous permissions when refresh is unavailable', async () => {
    getMe.mockResolvedValue({
      id: 'u1',

      agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
    });
    render(
      <AuthProvider>
        <Consumer />
      </AuthProvider>,
    );
    await waitFor(() =>
      expect(hasAgentPermission(current().user?.agent_access, 'agent.admin')).toBe(true),
    );
    getMe.mockRejectedValue(new Error('Gateway unavailable'));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(current().isAuthenticated).toBe(false));
    expect(current().user).toBeNull();
    expect(current().error).toBe('unavailable');
  });
});

// The admin console tells a refused session from a service it cannot reach by
// the status of the failed read, and asks again without the loading state.
describe('a failed session read', () => {
  function renderConsumer() {
    render(
      <AuthProvider>
        <Consumer />
      </AuthProvider>,
    );
  }

  it.each([
    [new APIError('SERVICE_UNAVAILABLE', 'HTTP 503', 503), 503],
    [new APIError('UNKNOWN_ERROR', 'Forbidden', 403), 403],
    [new APIError('NETWORK_ERROR', 'Failed to fetch'), null],
    [new Error('Gateway unavailable'), null],
  ])('keeps the status that answered %s', async (error, status) => {
    getMe.mockRejectedValue(error);
    renderConsumer();
    await waitFor(() => expect(current().error).toBe('unavailable'));
    expect(current().errorStatus).toBe(status);
  });

  it('is read again quietly: the failure stays until the answer replaces it', async () => {
    getMe.mockRejectedValueOnce(new APIError('SERVICE_UNAVAILABLE', 'HTTP 503', 503));
    renderConsumer();
    await waitFor(() => expect(current().error).toBe('unavailable'));
    const answer = held<{ id: string }>();
    getMe.mockReturnValueOnce(answer.promise);

    fireEvent.click(screen.getByRole('button', { name: 'Retry quietly' }));
    expect(getMe).toHaveBeenCalledTimes(2);
    expect(current()).toMatchObject({ loading: false, error: 'unavailable', errorStatus: 503 });

    await answer.answer({ id: 'u1' });
    expect(current()).toMatchObject({ loading: false, isAuthenticated: true });
    expect(current()).not.toHaveProperty('error');
  });

  it('counts a quiet read that does not answer in time as no answer', async () => {
    vi.useFakeTimers();
    try {
      getMe.mockRejectedValueOnce(new APIError('SERVICE_UNAVAILABLE', 'HTTP 503', 503));
      renderConsumer();
      await act(() => vi.advanceTimersByTimeAsync(0));
      expect(current().errorStatus).toBe(503);
      getMe.mockImplementationOnce(
        (signal) =>
          new Promise((_, reject) =>
            signal?.addEventListener('abort', () =>
              reject(new DOMException('The read took too long', 'AbortError')),
            ),
          ),
      );

      fireEvent.click(screen.getByRole('button', { name: 'Retry quietly' }));
      await act(() => vi.advanceTimersByTimeAsync(RETRY_TIMEOUT_MS - 1));
      expect(current().errorStatus).toBe(503);
      await act(() => vi.advanceTimersByTimeAsync(1));
      expect(current()).toMatchObject({ error: 'unavailable', errorStatus: null });
    } finally {
      vi.useRealTimers();
    }
  });
});

it('retains only the documented identity fields of a session', async () => {
  getMe.mockResolvedValue(
    Object.assign(
      { id: 'u1', agent_access: { allowed: true, permissions: ['agent.use' as const] } },
      { email: 'sentinel@example.test', user_name: 'Sentinel', role: 'admin' },
    ),
  );
  render(
    <AuthProvider>
      <Consumer />
    </AuthProvider>,
  );
  await waitFor(() => expect(current().loading).toBe(false));
  expect(current().user).toEqual({
    id: 'u1',
    email: 'sentinel@example.test',
    agent_access: { allowed: true, permissions: ['agent.use'] },
  });
  expect(current().user).not.toHaveProperty('role');
  expect(current().user).not.toHaveProperty('user_name');
});

it('clears only the signing-out user’s unsent side and composer drafts', async () => {
  getMe.mockResolvedValue({ id: 'draft-owner' });
  const ownSide = sideChatKeys('draft-owner', 'main', 'side-chat-1').draft;
  const otherSide = sideChatKeys('other-owner', 'main', 'side-chat-1').draft;
  sessionStorage.setItem(ownSide, 'private draft');
  sessionStorage.setItem(otherSide, 'other draft');
  const saved = JSON.stringify({ version: 1, value: 'private draft', revision: 1 });
  const own = [
    composerDraftStorageKey('draft-owner', 'new-task'),
    composerDraftStorageKey('draft-owner', 'athr_1'),
  ];
  const other = composerDraftStorageKey('other-owner', 'new-task');
  for (const key of [...own, other]) localStorage.setItem(key, saved);
  const trip = {
    task: 'private draft',
    repo: 'o/n',
    runtime: '',
    chosenModel: '',
    chosenModelConnectionId: '',
  };
  rememberReturn('/', trip, 'draft-owner');
  rememberReturn('/', trip, 'other-owner');
  render(
    <Providers siteConfig={NEUTRAL_SITE_CONFIG}>
      <Consumer />
    </Providers>,
  );
  await waitFor(() => expect(current().loading).toBe(false));
  fireEvent.click(screen.getByText('Sign out'));
  await waitFor(() => expect(current().isAuthenticated).toBe(false));

  expect(sessionStorage.getItem(ownSide)).toBeNull();
  expect(sessionStorage.getItem(otherSide)).toBe('other draft');
  for (const key of own) expect(localStorage.getItem(key)).toBeNull();
  expect(peekComposerDraft('draft-owner')).toBeNull();
  expect(localStorage.getItem(other)).toBe(saved);
  expect(peekComposerDraft('other-owner')?.task).toBe('private draft');
  localStorage.clear();
  sessionStorage.clear();
});

it('clears the side and announcement drafts of an account whose session expired, and keeps what it may still send', async () => {
  getMe.mockResolvedValue({ id: 'draft-owner' });
  const side = sideChatKeys('draft-owner', 'main', 'side-chat-1').draft;
  sessionStorage.setItem(side, 'private draft');
  keepAnnouncementDraft('draft-owner', { subject: 'private draft' });
  const composer = composerDraftStorageKey('draft-owner', 'new-task');
  localStorage.setItem(composer, 'private draft');
  keepSetupDraft('draft-owner', { slots: 2 });
  render(
    <Providers siteConfig={NEUTRAL_SITE_CONFIG}>
      <Consumer />
    </Providers>,
  );
  await waitFor(() => expect(current().loading).toBe(false));

  act(() => window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT)));

  expect(current().isAuthenticated).toBe(false);
  expect(sessionStorage.getItem(side)).toBeNull();
  expect(readAnnouncementDraft('draft-owner')).toBeNull();
  expect(localStorage.getItem(composer)).toBe('private draft');
  expect(readSetupDraft('draft-owner')).toEqual({ slots: 2 });
  localStorage.removeItem(composer);
  sessionStorage.clear();
});

describe('what a tab holds of an account that signs out in another', () => {
  const side = sideChatKeys('draft-owner', 'main', 'side-chat-1').draft;
  const inBrowser = composerDraftStorageKey('draft-owner', 'new-task');
  const trip = { repo: 'o/n', runtime: '', chosenModel: '', chosenModelConnectionId: '' };

  function typeAs(id: string) {
    sessionStorage.setItem(sideChatKeys(id, 'main', 'side-chat-1').draft, 'private draft');
    keepAnnouncementDraft(id, { subject: 'private draft' });
    rememberReturn('/', { task: 'private draft', ...trip }, id);
  }

  /** What this tab still holds that was typed. */
  const typed = (id: string) => [
    sessionStorage.getItem(sideChatKeys(id, 'main', 'side-chat-1').draft),
    readAnnouncementDraft(id),
    peekComposerDraft(id),
  ];

  async function openAs(id: string) {
    getMe.mockResolvedValue({ id });
    render(
      <Providers siteConfig={NEUTRAL_SITE_CONFIG}>
        <Consumer />
      </Providers>,
    );
    await waitFor(() => expect(current().user?.id).toBe(id));
  }

  /** What the tab in which `draft-owner` signs out tells the others. */
  async function signOutMessages(): Promise<unknown[]> {
    await openAs('draft-owner');
    vi.mocked(endSession).mockResolvedValue(undefined);
    const other = new BroadcastChannel('cloud-agent:session');
    const heard: unknown[] = [];
    const last = new Promise<void>((resolve) => {
      other.onmessage = ({ data }) => {
        if (data.userId !== 'draft-owner') heard.push(data);
        if (data.userId === null) resolve();
      };
    });
    fireEvent.click(screen.getByText('Sign out'));
    await last;
    other.close();
    cleanup();
    return heard;
  }

  function hear(messages: unknown[]) {
    const other = new BroadcastChannel('cloud-agent:session');
    for (const message of messages) other.postMessage(message);
    other.close();
  }

  afterEach(() => {
    localStorage.clear();
    sessionStorage.clear();
  });

  it('is gone before the tab shows signed out, and before the session is read', async () => {
    const messages = await signOutMessages();
    await openAs('draft-owner');
    typeAs('draft-owner');
    // Typed in the tab that signed out, once it had signed in again before this tab heard of it.
    localStorage.setItem(inBrowser, 'later draft');
    getMe.mockReturnValue(new Promise(() => {}));

    hear(messages);

    await waitFor(() => expect(sessionStorage.getItem(side)).toBeNull());
    expect(typed('draft-owner')).toEqual([null, null, null]);
    // The page is gone too, so nothing more can be typed in it.
    expect(current().loading).toBe(true);
    expect(localStorage.getItem(inBrowser)).toBe('later draft');
  });

  it('is gone where another account is signed in by then, which keeps its own', async () => {
    const messages = await signOutMessages();
    await openAs('second');
    typeAs('draft-owner');
    typeAs('second');

    hear(messages);

    await waitFor(() => expect(sessionStorage.getItem(side)).toBeNull());
    expect(typed('draft-owner')).toEqual([null, null, null]);
    expect(typed('second')).not.toContain(null);
    expect(current().user.id).toBe('second');
  });

  it('stays when the session ended in another way, as by a new password', async () => {
    await openAs('draft-owner');
    typeAs('draft-owner');
    getMe.mockResolvedValue(null);

    hear([{ userId: null }]);

    await waitFor(() => expect(current().isAuthenticated).toBe(false));
    expect(typed('draft-owner')).not.toContain(null);
  });
});

// Only the server's answer deletes the session cookie: showing a signed-out app after a failed
// request would leave the session working for whoever next opened this browser.
it('stays signed in, drafts kept, when the server did not end the session', async () => {
  getMe.mockResolvedValue({ id: 'draft-owner' });
  vi.mocked(endSession).mockRejectedValueOnce(
    new APIError('SERVICE_UNAVAILABLE', 'HTTP 502: Bad Gateway', 502),
  );
  const own = sideChatKeys('draft-owner', 'main', 'side-chat-1').draft;
  sessionStorage.setItem(own, 'private draft');
  const composer = composerDraftStorageKey('draft-owner', 'new-task');
  localStorage.setItem(composer, 'private draft');
  let logout: (() => Promise<void>) | undefined;
  function Capture() {
    const auth = useAuth();
    logout = auth.logout;
    return <output data-testid="auth">{JSON.stringify(auth.state)}</output>;
  }
  render(
    <Providers siteConfig={NEUTRAL_SITE_CONFIG}>
      <Capture />
    </Providers>,
  );
  await waitFor(() => expect(current().loading).toBe(false));

  await act(async () => {
    await expect(logout!()).rejects.toMatchObject({ statusCode: 502 });
  });

  expect(current().isAuthenticated).toBe(true);
  expect(current().user.id).toBe('draft-owner');
  expect(sessionStorage.getItem(own)).toBe('private draft');
  expect(localStorage.getItem(composer)).toBe('private draft');
  localStorage.removeItem(composer);
});

describe('AuthProvider and the browser’s other Agents tabs', () => {
  const access: AgentAccessApi = { allowed: true, permissions: ['agent.use'] };

  function announceFromAnotherTab(userId: string | null) {
    const tab = new BroadcastChannel('cloud-agent:session');
    tab.postMessage({ userId });
    tab.close();
  }

  async function renderAs(id: string) {
    getMe.mockResolvedValue({ id, agent_access: access });
    render(
      <AuthProvider>
        <Consumer />
      </AuthProvider>,
    );
    await waitFor(() => expect(current().user?.id).toBe(id));
  }

  it('follows another tab that switched the session, and keeps that it did', async () => {
    let auth: ReturnType<typeof useAuth> | undefined;
    function Switched() {
      auth = useAuth();
      return null;
    }
    getMe.mockResolvedValue({ id: 'first', agent_access: access });
    render(
      <AuthProvider>
        <Consumer />
        <Switched />
      </AuthProvider>,
    );
    await waitFor(() => expect(current().user?.id).toBe('first'));
    expect(auth?.sessionSwitched).toBe(false);
    getMe.mockResolvedValue({ id: 'second', agent_access: access });

    announceFromAnotherTab('second');

    await waitFor(() => expect(current().user?.id).toBe('second'));
    expect(auth?.sessionSwitched).toBe(true);
    act(() => auth?.acknowledgeSessionSwitch());
    expect(auth?.sessionSwitched).toBe(false);
  });

  it('signs this tab out when another one signed the session out', async () => {
    await renderAs('first');
    getMe.mockResolvedValue(null);

    announceFromAnotherTab(null);

    await waitFor(() => expect(current().isAuthenticated).toBe(false));
  });

  it('ignores an announcement of the account it already shows', async () => {
    await renderAs('first');
    getMe.mockClear();

    announceFromAnotherTab('first');
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(getMe).not.toHaveBeenCalled();
  });

  it('checks again when the tab is looked at', async () => {
    await renderAs('first');
    getMe.mockResolvedValue({ id: 'second', agent_access: access });
    vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 60_000);

    act(() => {
      window.dispatchEvent(new Event('focus'));
    });

    await waitFor(() => expect(current().user?.id).toBe('second'));
    vi.restoreAllMocks();
  });

  it('shows no loading state when that check finds the same account', async () => {
    await renderAs('first');
    getMe.mockClear();
    const loading: boolean[] = [];
    const observer = new MutationObserver(() => loading.push(current().loading));
    observer.observe(screen.getByTestId('auth'), {
      childList: true,
      characterData: true,
      subtree: true,
    });
    vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 60_000);

    act(() => {
      window.dispatchEvent(new Event('focus'));
    });

    await waitFor(() => expect(getMe).toHaveBeenCalledTimes(1));
    await new Promise((resolve) => setTimeout(resolve, 20));
    observer.disconnect();
    vi.restoreAllMocks();
    expect(loading).not.toContain(true);
    expect(current().user?.id).toBe('first');
  });

  function slowRead() {
    const answer = held<{ id: string; agent_access: AgentAccessApi } | null>();
    getMe.mockReturnValueOnce(answer.promise);
    return (me: { id: string; agent_access: AgentAccessApi } | null) =>
      act(async () => answer.resolve(me));
  }

  it('lets a sign-out in another tab outlast a first read asked before it', async () => {
    const reply = slowRead();
    render(
      <AuthProvider>
        <Consumer />
      </AuthProvider>,
    );
    getMe.mockResolvedValue(null);

    announceFromAnotherTab(null);
    await waitFor(() => expect(getMe).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(current().loading).toBe(false));
    await reply({ id: 'first', agent_access: access });

    expect(current().isAuthenticated).toBe(false);
    expect(current().user).toBeNull();
  });

  it('keeps the account another tab switched to when an older read answers last', async () => {
    let auth: ReturnType<typeof useAuth> | undefined;
    function Switched() {
      auth = useAuth();
      return null;
    }
    getMe.mockResolvedValue({ id: 'first', agent_access: access });
    render(
      <AuthProvider>
        <Consumer />
        <Switched />
      </AuthProvider>,
    );
    await waitFor(() => expect(current().user?.id).toBe('first'));
    const reply = slowRead();
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    getMe.mockResolvedValue({ id: 'second', agent_access: access });

    announceFromAnotherTab('second');
    await waitFor(() => expect(current().user?.id).toBe('second'));
    act(() => auth?.acknowledgeSessionSwitch());
    await reply({ id: 'first', agent_access: access });

    expect(current().user?.id).toBe('second');
    expect(auth?.sessionSwitched).toBe(false);
  });

  it('stays signed out when a read asked before signing out answers after it', async () => {
    await renderAs('first');
    vi.mocked(endSession).mockResolvedValue(undefined);
    const reply = slowRead();
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));

    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    await waitFor(() => expect(current().isAuthenticated).toBe(false));
    await reply({ id: 'first', agent_access: access });

    expect(current().isAuthenticated).toBe(false);
    expect(current().user).toBeNull();
  });

  it('tells the other tabs when it signs out', async () => {
    await renderAs('first');
    vi.mocked(endSession).mockResolvedValue(undefined);
    const heard: unknown[] = [];
    const tab = new BroadcastChannel('cloud-agent:session');
    tab.onmessage = (event) => heard.push(event.data);

    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));

    await waitFor(() => expect(heard).toContainEqual({ userId: null }));
    tab.close();
  });
});

it('same-account local approval and revocation update on focus without a loading remount', async () => {
  getMe.mockResolvedValue({
    id: 'local',
    email: 'local@example.test',
    agent_access: { allowed: false, permissions: [] },
  });
  render(
    <AuthProvider>
      <Consumer />
    </AuthProvider>,
  );
  await waitFor(() => expect(current().loading).toBe(false));
  getMe.mockResolvedValue({
    id: 'local',
    email: 'local@example.test',
    agent_access: { allowed: true, permissions: ['agent.use'] },
  });
  act(() => window.dispatchEvent(new Event('focus')));
  await waitFor(() => expect(current().user.agent_access.allowed).toBe(true));
  expect(current().loading).toBe(false);
  getMe.mockResolvedValue({
    id: 'local',
    email: 'local@example.test',
    agent_access: { allowed: false, permissions: [] },
  });
  vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 60_000);
  act(() => window.dispatchEvent(new Event('focus')));
  await waitFor(() => expect(current().user.agent_access.allowed).toBe(false));
  expect(current().isAuthenticated).toBe(true);
  expect(current().loading).toBe(false);
  vi.restoreAllMocks();
});

describe('a page whose request carried no session cookie', () => {
  function CookieHint() {
    const { noSessionCookie, refreshUser } = useAuth();
    return (
      <>
        <output data-testid="hint">{String(noSessionCookie)}</output>
        <button onClick={() => void refreshUser()}>Read again</button>
      </>
    );
  }
  const hint = () => screen.getByTestId('hint').textContent;

  function pending() {
    const answer = held<{ id: string } | null>();
    getMe.mockReturnValueOnce(answer.promise);
    return (user: { id: string } | null) => act(async () => answer.resolve(user));
  }

  it('says so only until the read loading it started answers', async () => {
    const answer = pending();
    render(
      <AuthProvider sessionCookie={false}>
        <CookieHint />
      </AuthProvider>,
    );
    expect(hint()).toBe('true');
    await answer(null);
    expect(hint()).toBe('false');
  });

  it('says so through a strict double mount, which reads twice on load', async () => {
    const first = pending();
    const second = pending();
    render(
      <StrictMode>
        <AuthProvider sessionCookie={false}>
          <CookieHint />
        </AuthProvider>
      </StrictMode>,
    );
    expect(hint()).toBe('true');
    await first(null);
    expect(hint()).toBe('true');
    await second(null);
    expect(hint()).toBe('false');
  });

  it('stops saying so when another read starts, which may follow a sign-in', async () => {
    pending();
    const later = pending();
    render(
      <AuthProvider sessionCookie={false}>
        <CookieHint />
      </AuthProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Read again' }));
    expect(hint()).toBe('false');
    await later({ id: 'u1' });
    expect(hint()).toBe('false');
  });

  it('never says so for a request that may have carried one', async () => {
    const answer = pending();
    render(
      <AuthProvider>
        <CookieHint />
      </AuthProvider>,
    );
    expect(hint()).toBe('false');
    await answer(null);
    expect(hint()).toBe('false');
  });
});

describe('a page the server found signed in', () => {
  const access: AgentAccessApi = { allowed: true, permissions: ['agent.use'] };
  const alice = { id: 'alice', email: 'alice@example.com', agent_access: access };
  const states: { loading: boolean; id?: string }[] = [];
  function Seen() {
    const { state, sessionSwitched } = useAuth();
    states.push({ loading: state.loading, id: state.user?.id });
    return <output data-testid="switched">{String(sessionSwitched)}</output>;
  }

  beforeEach(() => {
    states.length = 0;
    pinAccount(null);
  });
  afterEach(() => pinAccount(null));

  function open(user: Parameters<typeof AuthProvider>[0]['initialUser'] = alice) {
    render(
      <AuthProvider initialUser={user}>
        <Consumer />
        <Seen />
      </AuthProvider>,
    );
  }

  it('opens as that account, and asks once more without passing through loading', async () => {
    const answer = held<typeof alice | null>();
    getMe.mockReturnValueOnce(answer.promise);
    open();
    expect(current()).toMatchObject({ isAuthenticated: true, loading: false, user: alice });
    expect(getMe).toHaveBeenCalledTimes(1);

    await answer.answer({ ...alice, email: 'new@example.com' });

    expect(current().user.email).toBe('new@example.com');
    expect(getMe).toHaveBeenCalledTimes(1);
    expect(states.map((state) => state.loading)).not.toContain(true);
  });

  it('admits only the documented identity fields', () => {
    getMe.mockReturnValue(new Promise(() => {}));
    open({ ...alice, session_token: 'never-copy' } as never);
    expect(current().user).toEqual(alice);
  });

  it('pins that account before anything on the page can send a request', async () => {
    getMe.mockResolvedValue(alice);
    const fetch = vi.fn(async (_url: string, _init: RequestInit) => new Response('{}'));
    vi.stubGlobal('fetch', fetch);
    function Reader() {
      useEffect(() => void fetchWithAuth('/v1/agent/projects'), []);
      return null;
    }
    render(
      <AuthProvider initialUser={alice}>
        <Reader />
      </AuthProvider>,
    );
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
    const headers = new Headers(fetch.mock.calls[0][1].headers);
    expect(headers.get('X-Agent-Account')).toBe('alice');
  });

  it('signs out when the session has ended since', async () => {
    getMe.mockResolvedValue(null);
    open();
    await waitFor(() => expect(current().isAuthenticated).toBe(false));
    expect(current()).toMatchObject({ loading: false, user: null });
  });

  it('gives way to the account the browser switched to since, and says so', async () => {
    const bob = { id: 'bob', agent_access: access };
    const again = held<typeof bob>();
    getMe.mockResolvedValueOnce(bob).mockReturnValueOnce(again.promise);
    open();
    await waitFor(() => expect(current().loading).toBe(true));
    await again.answer(bob);
    expect(current().user?.id).toBe('bob');
    expect(screen.getByTestId('switched')).toHaveTextContent('true');
    // Never the first account's page once the second is known.
    const last = states.findIndex((state) => state.id === 'bob');
    expect(states.slice(last).every((state) => state.id === 'bob')).toBe(true);
  });

  it('keeps the page when that second read gets no answer', async () => {
    getMe.mockRejectedValue(new APIError('NETWORK_ERROR', 'down'));
    open();
    await waitFor(() => expect(getMe).toHaveBeenCalledTimes(1));
    await act(async () => {});
    expect(current()).toMatchObject({ isAuthenticated: true, user: { id: 'alice' } });
    expect(current().error).toBeUndefined();
  });

  it('tells the other tabs, which may show another account', async () => {
    const heard: unknown[] = [];
    const tab = new BroadcastChannel('cloud-agent:session');
    tab.onmessage = (event) => heard.push(event.data);
    getMe.mockResolvedValue(alice);
    open();
    await waitFor(() => expect(heard).toContainEqual({ userId: 'alice' }));
    tab.close();
  });

  it('takes no account from a page payload that arrives later', async () => {
    getMe.mockResolvedValue(alice);
    const page = (user: typeof alice) => (
      <AuthProvider initialUser={user}>
        <Consumer />
      </AuthProvider>
    );
    const { rerender } = render(page(alice));
    vi.mocked(endSession).mockResolvedValue(undefined);
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    await waitFor(() => expect(current().isAuthenticated).toBe(false));
    rerender(page({ ...alice }));
    expect(current()).toMatchObject({ isAuthenticated: false, user: null });
  });
});
