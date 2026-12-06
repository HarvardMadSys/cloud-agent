// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// The page the sign-in provider sends the browser back to: it finishes the
// trip once, then goes where a password sign-in would, on to model sign-in for
// a new account, or back to the Account page after a link.

import { StrictMode } from 'react';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as accounts from '@/lib/api/accounts';
import * as models from '@/lib/api/modelConnections';
import type { ModelConnectionList } from '@/lib/api/modelConnections';
import type { SessionUserApi } from '@/lib/api/session';
import { announceSession } from '@/lib/auth/sessionSync';
import { APIError } from '@/lib/utils/errors';
import { takeReturnPath } from '../agents/githubReturn';
import { ProviderCallback } from './ProviderCallback';
import { leaveCallback, rememberProviderTrip } from './providerTrip';

const nav = vi.hoisted(() => ({ params: new URLSearchParams() }));
vi.mock('next/navigation', () => ({ useSearchParams: () => nav.params }));
vi.mock('@/lib/auth/sessionSync', () => ({ announceSession: vi.fn() }));
vi.mock('@/lib/api/accounts', () => ({ finishProviderSignIn: vi.fn() }));
vi.mock('@/lib/api/modelConnections', () => ({
  listModelConnections: vi.fn(),
  startModelSignIn: vi.fn(),
}));
vi.mock('./providerTrip', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./providerTrip')>()),
  leaveCallback: vi.fn(),
}));

const ALLOWED: SessionUserApi = {
  id: 'acct-1',
  agent_access: { allowed: true, permissions: ['agent.use'] },
};
const WAITING: SessionUserApi = {
  id: 'acct-2',
  agent_access: { allowed: false, permissions: [] },
};
const finish = vi.mocked(accounts.finishProviderSignIn);
const list = vi.mocked(models.listModelConnections);

function arrive(query: string) {
  nav.params = new URLSearchParams(query);
}
function offering(name: string | null) {
  const sign_in = name ? { name, base_url: 'https://models.example/v1' } : null;
  list.mockResolvedValue({ connections: [], sign_in } as unknown as ModelConnectionList);
}

beforeEach(() => {
  vi.resetAllMocks();
  window.sessionStorage.clear();
  arrive('code=c0de&state=st4te');
});
afterEach(cleanup);

describe('finishing a sign-in', () => {
  it('lands an account with Agent use where its sign-in started', async () => {
    rememberProviderTrip({ kind: 'sign_in', returnTo: '/projects/1' });
    finish.mockResolvedValue({ outcome: 'signed_in', session: ALLOWED });
    render(<ProviderCallback />);
    await waitFor(() => expect(leaveCallback).toHaveBeenCalledWith('/projects/1'));
    expect(finish).toHaveBeenCalledWith('c0de', 'st4te');
    expect(announceSession).toHaveBeenCalledWith('acct-1');
    expect(list).not.toHaveBeenCalled();
  });

  it('returns a sign-in made again to confirm a change to the page it started on', async () => {
    rememberProviderTrip({ kind: 'again', returnTo: '/account' });
    finish.mockResolvedValue({ outcome: 'signed_in', session: WAITING });
    render(<ProviderCallback />);
    await waitFor(() => expect(leaveCallback).toHaveBeenCalledWith('/account'));
    expect(list).not.toHaveBeenCalled();
  });

  it('sends an account without Agent use to the waiting list', async () => {
    rememberProviderTrip({ kind: 'sign_in', returnTo: '/projects/1' });
    finish.mockResolvedValue({ outcome: 'signed_in', session: WAITING });
    render(<ProviderCallback />);
    await waitFor(() => expect(leaveCallback).toHaveBeenCalledWith('/waiting-list'));
    expect(announceSession).toHaveBeenCalledWith('acct-2');
  });

  it('lands on the home page when this tab forgot where the sign-in started', async () => {
    finish.mockResolvedValue({ outcome: 'signed_in', session: ALLOWED });
    render(<ProviderCallback />);
    await waitFor(() => expect(leaveCallback).toHaveBeenCalledWith('/'));
  });

  it('finishes once under Strict Mode, whose effects run twice', async () => {
    finish.mockResolvedValue({ outcome: 'signed_in', session: ALLOWED });
    render(
      <StrictMode>
        <ProviderCallback />
      </StrictMode>,
    );
    await waitFor(() => expect(leaveCallback).toHaveBeenCalledTimes(1));
    expect(finish).toHaveBeenCalledTimes(1);
  });

  it('carries on after a refresh instead of sending a spent code again', async () => {
    finish.mockResolvedValue({ outcome: 'signed_in', session: ALLOWED });
    render(<ProviderCallback />);
    await waitFor(() => expect(leaveCallback).toHaveBeenCalledWith('/'));
    cleanup();
    finish.mockClear();
    vi.mocked(leaveCallback).mockClear();
    render(<ProviderCallback />);
    await waitFor(() => expect(leaveCallback).toHaveBeenCalledWith('/'));
    expect(finish).not.toHaveBeenCalled();
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('a new account', () => {
  it('goes straight on to model sign-in, which then returns where the sign-in started', async () => {
    rememberProviderTrip({ kind: 'sign_in', returnTo: '/projects/1' });
    finish.mockResolvedValue({ outcome: 'created', session: ALLOWED });
    offering('Example Inference Models');
    vi.mocked(models.startModelSignIn).mockResolvedValue('https://models.example/authorize?s=1');
    render(<ProviderCallback />);
    await waitFor(() =>
      expect(leaveCallback).toHaveBeenCalledWith('https://models.example/authorize?s=1'),
    );
    expect(screen.getByRole('status')).toHaveTextContent('Opening Example Inference Models…');
    expect(announceSession).toHaveBeenCalledWith('acct-1');
    expect(takeReturnPath()).toBe('/projects/1');
  });

  it.each([
    ['none is offered', () => offering(null)],
    ['the connections cannot be read', () => list.mockRejectedValue(new Error('down'))],
    [
      'model sign-in cannot start',
      () => {
        offering('Example Inference Models');
        vi.mocked(models.startModelSignIn).mockRejectedValue(new Error('down'));
      },
    ],
  ])('is signed in all the same when %s', async (_case, arrange) => {
    rememberProviderTrip({ kind: 'sign_in', returnTo: '/projects/1' });
    finish.mockResolvedValue({ outcome: 'created', session: ALLOWED });
    arrange();
    render(<ProviderCallback />);
    await waitFor(() => expect(leaveCallback).toHaveBeenCalledWith('/projects/1'));
    expect(takeReturnPath()).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('waiting for approval goes to the waiting list, not to model sign-in', async () => {
    finish.mockResolvedValue({ outcome: 'created', session: WAITING });
    offering('Example Inference Models');
    render(<ProviderCallback />);
    await waitFor(() => expect(leaveCallback).toHaveBeenCalledWith('/waiting-list'));
    expect(list).not.toHaveBeenCalled();
  });
});

describe('linking', () => {
  it('returns to the Account page the link started on, saying it was made', async () => {
    rememberProviderTrip({ kind: 'link', returnTo: '/account' });
    // A link keeps the session it had: the answer carries none.
    finish.mockResolvedValue({ outcome: 'linked' });
    render(<ProviderCallback />);
    await waitFor(() => expect(leaveCallback).toHaveBeenCalledWith('/account?provider=linked'));
    expect(announceSession).not.toHaveBeenCalled();
    expect(list).not.toHaveBeenCalled();
  });

  it('returns to the Agent Account settings when this tab forgot where the link started', async () => {
    finish.mockResolvedValue({ outcome: 'linked' });
    render(<ProviderCallback />);
    await waitFor(() =>
      expect(leaveCallback).toHaveBeenCalledWith('/settings/account?provider=linked'),
    );
  });

  it('offers the way back to the Account page when a link is refused', async () => {
    rememberProviderTrip({ kind: 'link', returnTo: '/settings/account' });
    finish.mockRejectedValue(new APIError('provider_identity_linked', 'Linked elsewhere.', 409));
    render(<ProviderCallback />);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'already linked to another account here',
    );
    expect(screen.getByRole('heading', { name: 'Could not link the account' })).toBeVisible();
    expect(screen.getByRole('link', { name: 'Back to Account' })).toHaveAttribute(
      'href',
      '/settings/account',
    );
  });
});

describe('what cannot be finished', () => {
  it.each([
    ['', 'opened without the details'],
    ['state=st4te', 'opened without the details'],
    ['code=c0de', 'opened without the details'],
    ['error=access_denied&state=st4te', 'did not sign you in'],
  ])('says what is wrong with the address %j, sending nothing', async (query, text) => {
    arrive(query);
    render(<ProviderCallback />);
    expect(await screen.findByRole('alert')).toHaveTextContent(text);
    expect(finish).not.toHaveBeenCalled();
    expect(screen.getByRole('link', { name: 'Back to sign in' })).toHaveAttribute('href', '/login');
  });

  it.each([
    ['provider_sign_in_expired', 400, 'expired or was already used'],
    ['provider_sign_in_refused', 400, 'could not confirm who you are'],
    ['provider_sign_in_unavailable', 503, 'cannot be reached right now'],
    ['sign_in_provider_unavailable', 404, 'not available right now'],
    ['signup_disabled', 403, 'new accounts cannot be created'],
    ['provider_identity_linked', 409, 'already linked to another account here'],
    ['provider_already_linked', 409, 'Unlink it on your Account page first'],
    ['account_changed', 409, 'changed while this was in progress'],
    ['sign_in_provider_unconfigured', 503, 'not available right now'],
  ])('explains %s in the reader’s language', async (code, status, text) => {
    finish.mockRejectedValue(new APIError(code, 'Server words.', status));
    render(<ProviderCallback />);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(text);
    expect(alert).not.toHaveTextContent('Server words.');
    expect(screen.getByRole('heading', { name: 'Could not sign in' })).toBeVisible();
    expect(leaveCallback).not.toHaveBeenCalled();
  });

  it.each([
    ['account_suspended', 403, 'This account is suspended.'],
    ['account_deleted', 403, 'This account was deleted.'],
    ['browser_full', 409, 'This browser has as many accounts as it can hold.'],
    ['client_unresolved', 503, 'Your address could not be checked. Try again later.'],
  ])('shows %s in the server’s words, as a password sign-in does', async (code, status, words) => {
    finish.mockRejectedValue(new APIError(code, words, status));
    render(<ProviderCallback />);
    expect(await screen.findByRole('alert')).toHaveTextContent(words);
    expect(announceSession).not.toHaveBeenCalled();
    expect(leaveCallback).not.toHaveBeenCalled();
  });

  it('says it could not finish when the refusal has no words', async () => {
    finish.mockRejectedValue(new APIError('UNKNOWN_ERROR', '', 500));
    render(<ProviderCallback />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not finish signing in.');
  });
});
