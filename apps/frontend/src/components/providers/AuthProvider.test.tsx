// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { StrictMode } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentAccessApi } from '@/lib/api/session';

vi.mock('@/lib/api/session', () => ({ getSessionUser: vi.fn(), endSession: vi.fn() }));

import { composerDraftStorageKey } from '@/components/features/agents/composer/useComposerDraft';
import { sideChatKeys } from '@/components/features/agents/conversation/sideChatStorage';
import { peekComposerDraft, rememberReturn } from '@/components/features/agents/githubReturn';
import { endSession, getSessionUser } from '@/lib/api/session';
import { APIError } from '@/lib/utils/errors';
import { AuthProvider, hasAgentPermission, RETRY_TIMEOUT_MS, useAuth } from './AuthProvider';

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
  it.each([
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
  ])('denies malformed or missing decisions: %j', (decision) => {
    expect(hasAgentPermission(decision as AgentAccessApi, 'agent.use')).toBe(false);
    expect(hasAgentPermission(decision as AgentAccessApi, 'agent.admin')).toBe(false);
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
    let answer!: (me: { id: string }) => void;
    getMe.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));

    fireEvent.click(screen.getByRole('button', { name: 'Retry quietly' }));
    expect(getMe).toHaveBeenCalledTimes(2);
    expect(current()).toMatchObject({ loading: false, error: 'unavailable', errorStatus: 503 });

    await act(async () => answer({ id: 'u1' }));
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
  // The account's email is part of its identity; a stray name or role is not.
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
  // The copies noted for a trip to GitHub, kept in the tab.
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
    <AuthProvider>
      <Consumer />
    </AuthProvider>,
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

// The session is a signed token, and only the server's answer deletes the
// cookie carrying it. Showing a signed-out app after a failed request left
// the session working for whoever next opened this browser.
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
    <AuthProvider>
      <Capture />
    </AuthProvider>,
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

  // Another tab of the same browser, as BroadcastChannel sees one.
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
    let answer!: (me: { id: string; agent_access: AgentAccessApi } | null) => void;
    getMe.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    return (me: { id: string; agent_access: AgentAccessApi } | null) => act(async () => answer(me));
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
    let answer: (user: { id: string } | null) => void = () => {};
    getMe.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    return (user: { id: string } | null) => act(async () => answer(user));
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
