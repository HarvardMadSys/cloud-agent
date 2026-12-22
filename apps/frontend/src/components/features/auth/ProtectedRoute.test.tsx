// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// The session BFF is mocked: what is tested is the browser's half of the contract.

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { renderToString } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/api/session', () => ({
  getSessionUser: vi.fn(),
  endSession: vi.fn(),
}));

import { getSessionUser, type SessionUserApi } from '@/lib/api/session';
import { AuthProvider } from '@/components/providers/AuthProvider';
import { ProtectedRoute } from './ProtectedRoute';
import { APIError } from '@/lib/utils/errors';
import type { ComponentProps } from 'react';

const assign = vi.fn();

function stubLocation(pathname = '/task-1', search = '?tab=diff') {
  Object.defineProperty(window, 'location', {
    configurable: true,
    writable: true,
    value: { origin: 'https://agents.example.org', pathname, search, assign },
  });
}

function renderApp(props: Omit<ComponentProps<typeof ProtectedRoute>, 'children'> = {}) {
  return render(
    <AuthProvider>
      <ProtectedRoute {...props}>
        <p>task list</p>
      </ProtectedRoute>
    </AuthProvider>,
  );
}

describe('ProtectedRoute', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    stubLocation();
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it.each(['direct', 'detail'])(
    'keeps configuration failures non-retryable through the real %s response parser',
    async (envelope) => {
      const sessionApi =
        await vi.importActual<typeof import('@/lib/api/session')>('@/lib/api/session');
      vi.mocked(getSessionUser).mockImplementation(sessionApi.getSessionUser);
      const body = {
        error: {
          type: 'agent_configuration_error',
          message: 'An invalid token is configured; the deployment credential has expired.',
        },
      };
      const fetchMock = vi.fn().mockResolvedValue(
        new Response(JSON.stringify(envelope === 'detail' ? { detail: body } : body), {
          status: 503,
        }),
      );
      vi.stubGlobal('fetch', fetchMock);

      renderApp();

      expect(await screen.findByRole('alert')).toHaveTextContent('not configured correctly');
      expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
      expect(screen.queryByText('task list')).not.toBeInTheDocument();
      expect(assign).not.toHaveBeenCalled();
      expect(fetchMock).toHaveBeenCalledTimes(1);
    },
  );

  it.each([
    [new APIError('UNKNOWN_ERROR', 'Not found', 404), 'not configured correctly'],
    [new APIError('invalid_session_response', 'Invalid response', 200), 'unexpected response'],
  ])('requires operator action for %s instead of offering a dead retry', async (error, message) => {
    vi.mocked(getSessionUser).mockRejectedValue(error);
    renderApp();
    expect(await screen.findByRole('alert')).toHaveTextContent(message as string);
    expect(assign).not.toHaveBeenCalled();
    expect(screen.queryByText('task list')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
    expect(getSessionUser).toHaveBeenCalledTimes(1);
  });

  it('offers retry after an outage without redirecting or rendering protected content', async () => {
    vi.mocked(getSessionUser).mockRejectedValueOnce(new Error('Gateway unavailable'));
    renderApp();

    expect(await screen.findByRole('alert')).toHaveTextContent('cannot confirm your access');
    expect(assign).not.toHaveBeenCalled();
    expect(screen.queryByText('task list')).not.toBeInTheDocument();

    vi.mocked(getSessionUser).mockResolvedValue({ id: 'u1' });
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('task list')).toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });

  it('shows the view it was given in place of the outage notice', async () => {
    vi.mocked(getSessionUser).mockRejectedValueOnce(new APIError('NETWORK_ERROR', 'No answer'));
    renderApp({ unavailable: <h1>admin outage</h1> });

    expect(await screen.findByRole('heading', { name: 'admin outage' })).toBeInTheDocument();
    expect(screen.queryByText(/cannot confirm your access/)).not.toBeInTheDocument();
    expect(screen.queryByText('task list')).not.toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });

  it('keeps the configuration notice when given an outage view', async () => {
    vi.mocked(getSessionUser).mockRejectedValueOnce(new APIError('UNKNOWN_ERROR', 'Gone', 404));
    renderApp({ unavailable: <h1>admin outage</h1> });

    expect(await screen.findByRole('alert')).toHaveTextContent('not configured correctly');
    expect(screen.queryByRole('heading', { name: 'admin outage' })).not.toBeInTheDocument();
  });

  it("sends an unauthenticated visitor to this app's own login page, building no PKCE flow and parking nothing a script could read", async () => {
    vi.mocked(getSessionUser).mockResolvedValue(null);

    renderApp();

    await waitFor(() => expect(assign).toHaveBeenCalledOnce());
    const target = assign.mock.calls[0][0] as string;
    const url = new URL(target, 'https://agents.example.org');

    expect(url.pathname).toBe('/login');
    expect(url.searchParams.get('return_to')).toBe('/task-1?tab=diff');
    expect(screen.queryByText('task list')).not.toBeInTheDocument();

    // The PKCE verifier and the identity token live in the control plane: nothing in browser
    // storage, and nothing on the wire from here but a landing path.
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
    for (const leaked of ['code_challenge', 'code_verifier', 'client_id']) {
      expect(target).not.toContain(leaked);
    }
  });

  it('shows a signed-out visitor the page it was given instead of sending them to sign in', async () => {
    vi.mocked(getSessionUser).mockResolvedValue(null);
    stubLocation('/', '');

    renderApp({ signedOut: <h1>home page</h1> });

    expect(await screen.findByRole('heading', { name: 'home page' })).toBeInTheDocument();
    expect(screen.queryByText('task list')).not.toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });

  it('gives a signed-in user the app, not the signed-out page', async () => {
    vi.mocked(getSessionUser).mockResolvedValue({ id: 'u1' });

    renderApp({ signedOut: <h1>home page</h1> });

    expect(await screen.findByText('task list')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'home page' })).not.toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });

  it('still reports an outage rather than showing the signed-out page', async () => {
    vi.mocked(getSessionUser).mockRejectedValueOnce(new Error('Control plane unavailable'));

    renderApp({ signedOut: <h1>home page</h1> });

    expect(await screen.findByRole('alert')).toHaveTextContent('cannot confirm your access');
    expect(screen.queryByRole('heading', { name: 'home page' })).not.toBeInTheDocument();
  });

  it('refuses to sign in rather than loop when the server says it cannot', async () => {
    // The browser learns the refusal by being sent back with a flag. Asking again would loop.
    vi.mocked(getSessionUser).mockResolvedValue(null);
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...window.location, assign, search: '?sign_in_error=unavailable' },
    });

    renderApp();

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Sign-in is not configured for this deployment.',
    );
    expect(assign).not.toHaveBeenCalled();
  });
});

// The request for the page carried no session cookie, so the read under way can
// find nobody signed in: the home page shows at once rather than after it (#1678).
describe('ProtectedRoute for a request with no session cookie', () => {
  const spinner = () => document.querySelector('.animate-spin');
  let answer: (user: SessionUserApi | null) => void;
  let refuse: (error: unknown) => void;

  beforeEach(() => {
    vi.clearAllMocks();
    stubLocation('/', '');
    vi.mocked(getSessionUser).mockReturnValue(
      new Promise((resolve, reject) => {
        answer = resolve;
        refuse = reject;
      }),
    );
  });
  afterEach(cleanup);

  function renderHome({ sessionCookie }: { sessionCookie: boolean }) {
    let mounts = 0;
    function Home() {
      useState(() => (mounts += 1));
      return <h1>home page</h1>;
    }
    render(
      <AuthProvider sessionCookie={sessionCookie}>
        <ProtectedRoute signedOut={<Home />}>
          <p>task list</p>
        </ProtectedRoute>
      </AuthProvider>,
    );
    return { mounts: () => mounts };
  }

  it('shows the home page before the read answers, and keeps it when it finds nobody', async () => {
    const home = renderHome({ sessionCookie: false });

    expect(screen.getByRole('heading', { name: 'home page' })).toBeInTheDocument();
    expect(spinner()).toBeNull();
    expect(getSessionUser).toHaveBeenCalledOnce();

    await act(async () => answer(null));
    expect(screen.getByRole('heading', { name: 'home page' })).toBeInTheDocument();
    expect(home.mounts()).toBe(1);
    expect(assign).not.toHaveBeenCalled();
  });

  it('opens the app if the read finds someone after all', async () => {
    renderHome({ sessionCookie: false });
    await act(async () => answer({ id: 'u1' }));
    expect(screen.getByText('task list')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'home page' })).not.toBeInTheDocument();
  });

  it('still shows the read’s failure in place of the home page', async () => {
    renderHome({ sessionCookie: false });
    await act(async () => refuse(new Error('Control plane unavailable')));
    expect(screen.getByRole('alert')).toHaveTextContent('cannot confirm your access');
    expect(screen.queryByRole('heading', { name: 'home page' })).not.toBeInTheDocument();

    vi.mocked(getSessionUser).mockReturnValue(new Promise(() => {}));
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(spinner()).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'home page' })).not.toBeInTheDocument();
  });

  it('never shows a browser that holds a session cookie the home page first', async () => {
    renderHome({ sessionCookie: true });
    expect(spinner()).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'home page' })).not.toBeInTheDocument();

    await act(async () => answer({ id: 'u1' }));
    expect(screen.getByText('task list')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'home page' })).not.toBeInTheDocument();
  });

  it('changes nothing for a route with no signed-out page', async () => {
    stubLocation('/task-1', '');
    render(
      <AuthProvider sessionCookie={false}>
        <ProtectedRoute>
          <p>task list</p>
        </ProtectedRoute>
      </AuthProvider>,
    );
    expect(spinner()).toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();

    await act(async () => answer(null));
    expect(assign).toHaveBeenCalledOnce();
  });
});

describe('a page that opens with a frame', () => {
  const user = { id: 'u1', agent_access: { allowed: true, permissions: ['agent.use' as const] } };

  function route(initialUser?: typeof user) {
    return (
      <AuthProvider initialUser={initialUser}>
        <ProtectedRoute opening={<p>frame</p>}>
          <p>task list</p>
        </ProtectedRoute>
      </AuthProvider>
    );
  }

  beforeEach(() => {
    vi.clearAllMocks();
    stubLocation('/', '');
  });
  afterEach(cleanup);

  it('puts the frame, and nothing of the page behind it, in the server’s HTML', () => {
    const html = renderToString(route(user));
    expect(html).toContain('frame');
    expect(html).not.toContain('task list');
    expect(html).not.toContain('animate-spin');
  });

  it('keeps the spinner when the server could not tell who is signed in', () => {
    const html = renderToString(route());
    expect(html).toContain('animate-spin');
    expect(html).not.toContain('frame');
  });

  it('gives way to the page as soon as the browser can draw it', () => {
    vi.mocked(getSessionUser).mockReturnValue(new Promise(() => {}));
    render(route(user));
    expect(screen.getByText('task list')).toBeInTheDocument();
    expect(screen.queryByText('frame')).not.toBeInTheDocument();
  });
});
