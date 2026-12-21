// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// Both halves of the gate: an unauthenticated visitor is sent to the
// gateway with a PKCE challenge, and an authenticated one sees the app.
//
// The session BFF is mocked rather than served — what is being tested is the
// browser's half of the contract, and a real control plane would only add a
// second thing that can be wrong.

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/api/session', () => ({
  getSessionUser: vi.fn(),
  endSession: vi.fn(),
}));

import { getSessionUser, type SessionUserApi } from '@/lib/api/session';
import { AuthProvider } from '@/components/providers/AuthProvider';
import { ProtectedRoute } from './ProtectedRoute';
import { APIError } from '@/lib/utils/errors';

const assign = vi.fn();

function stubLocation(pathname = '/task-1', search = '?tab=diff') {
  Object.defineProperty(window, 'location', {
    configurable: true,
    writable: true,
    value: { origin: 'https://agents.example.org', pathname, search, assign },
  });
}

function renderApp() {
  return render(
    <AuthProvider>
      <ProtectedRoute>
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

  // The admin console passes its own view, which keeps its sections and tries
  // again by itself; the other errors still need the operator.
  it('shows the view it was given in place of the outage notice', async () => {
    vi.mocked(getSessionUser).mockRejectedValueOnce(new APIError('NETWORK_ERROR', 'No answer'));
    render(
      <AuthProvider>
        <ProtectedRoute unavailable={<h1>admin outage</h1>}>
          <p>task list</p>
        </ProtectedRoute>
      </AuthProvider>,
    );

    expect(await screen.findByRole('heading', { name: 'admin outage' })).toBeInTheDocument();
    expect(screen.queryByText(/cannot confirm your access/)).not.toBeInTheDocument();
    expect(screen.queryByText('task list')).not.toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });

  it('keeps the configuration notice when given an outage view', async () => {
    vi.mocked(getSessionUser).mockRejectedValueOnce(new APIError('UNKNOWN_ERROR', 'Gone', 404));
    render(
      <AuthProvider>
        <ProtectedRoute unavailable={<h1>admin outage</h1>}>
          <p>task list</p>
        </ProtectedRoute>
      </AuthProvider>,
    );

    expect(await screen.findByRole('alert')).toHaveTextContent('not configured correctly');
    expect(screen.queryByRole('heading', { name: 'admin outage' })).not.toBeInTheDocument();
  });

  it("sends an unauthenticated visitor to this app's own login page, building no PKCE flow and parking nothing a script could read", async () => {
    // Not straight at the control plane. Somebody who has never seen this
    // service should be told what it is and which authority they are about to
    // authenticate against, rather than arriving at a third party's consent
    // screen having been bounced through two redirects.
    vi.mocked(getSessionUser).mockResolvedValue(null);

    renderApp();

    await waitFor(() => expect(assign).toHaveBeenCalledOnce());
    const target = assign.mock.calls[0][0] as string;
    const url = new URL(target, 'https://agents.example.org');

    expect(url.pathname).toBe('/login');
    expect(url.searchParams.get('return_to')).toBe('/task-1?tab=diff');
    expect(screen.queryByText('task list')).not.toBeInTheDocument();

    // The regression this whole change exists to prevent. The verifier used to
    // be minted here and parked in `localStorage`, and the callback page
    // redeemed the code for the gateway's identity token — two bearer
    // credentials in page JavaScript. Both now live in the control plane, so
    // there is nothing in browser storage and nothing on the wire from here
    // but a landing path.
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
    for (const leaked of ['code_challenge', 'code_verifier', 'client_id']) {
      expect(target).not.toContain(leaked);
    }
  });

  it('shows a signed-out visitor the page it was given instead of sending them to sign in', async () => {
    // The app's root passes its home page here; every other route passes nothing.
    vi.mocked(getSessionUser).mockResolvedValue(null);
    stubLocation('/', '');

    render(
      <AuthProvider>
        <ProtectedRoute signedOut={<h1>home page</h1>}>
          <p>task list</p>
        </ProtectedRoute>
      </AuthProvider>,
    );

    expect(await screen.findByRole('heading', { name: 'home page' })).toBeInTheDocument();
    expect(screen.queryByText('task list')).not.toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });

  it('gives a signed-in user the app, not the signed-out page', async () => {
    vi.mocked(getSessionUser).mockResolvedValue({ id: 'u1' });

    render(
      <AuthProvider>
        <ProtectedRoute signedOut={<h1>home page</h1>}>
          <p>task list</p>
        </ProtectedRoute>
      </AuthProvider>,
    );

    expect(await screen.findByText('task list')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'home page' })).not.toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });

  it('still reports an outage rather than showing the signed-out page', async () => {
    vi.mocked(getSessionUser).mockRejectedValueOnce(new Error('Control plane unavailable'));

    render(
      <AuthProvider>
        <ProtectedRoute signedOut={<h1>home page</h1>}>
          <p>task list</p>
        </ProtectedRoute>
      </AuthProvider>,
    );

    expect(await screen.findByRole('alert')).toHaveTextContent('cannot confirm your access');
    expect(screen.queryByRole('heading', { name: 'home page' })).not.toBeInTheDocument();
  });

  it('refuses to sign in rather than loop when the server says it cannot', async () => {
    // The browser cannot see the control plane's configuration, so it learns
    // this by being sent back with a flag. Asking again would be told the same
    // thing again — which is the loop this refusal exists to prevent.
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
      // Counted on mount, so a page torn down and built again shows.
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

    // Trying again after it is an ordinary read, with nothing to go on.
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
