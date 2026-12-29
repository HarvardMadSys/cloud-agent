// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Providers } from '@/app/Providers';
import { useAuth } from '@/components/providers';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';
import { AUTH_EXPIRED_EVENT } from '@/lib/api/client';
import { endSession, getSessionUser } from '@/lib/api/session';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { createAccountResource } from './accountResource';
import { held } from '@/test/heldRequest';

vi.mock('@/lib/api/session', () => ({ getSessionUser: vi.fn(), endSession: vi.fn() }));
vi.mock('@/lib/api/accountSelf', () => ({ saveAccountLocale: async () => ({ chosen_at: null }) }));

const load = vi.fn<(signal: AbortSignal) => Promise<string>>();
const resource = createAccountResource((signal) => load(signal));

function Consumer() {
  const { state, logout, refreshUser } = useAuth();
  const { data } = resource.useResource(state.user?.id);
  return (
    <>
      <output data-testid="account">{state.user?.id ?? 'signed-out'}</output>
      <output data-testid="cached">{data ?? 'empty'}</output>
      <button onClick={() => void logout().catch(() => {})}>Sign out</button>
      <button onClick={() => void refreshUser()}>Refresh</button>
    </>
  );
}

async function open() {
  render(
    <Providers siteConfig={NEUTRAL_SITE_CONFIG}>
      <Consumer />
    </Providers>,
  );
  await waitFor(() => expect(screen.getByTestId('cached')).toHaveTextContent('Alice private data'));
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(getSessionUser).mockResolvedValue({ id: 'alice' });
  vi.mocked(endSession).mockResolvedValue(undefined);
  load.mockResolvedValue('Alice private data');
});
afterEach(cleanup);

describe('account cache session lifetime', () => {
  it.each(['sign-out', 'expired', 'missing-session', 'unavailable-session'])(
    'drops cached data after %s, including when the same account signs back in',
    async (transition) => {
      await open();
      appQueryClient.setQueryData(['private'], 'Alice private data');
      if (transition === 'sign-out') fireEvent.click(screen.getByText('Sign out'));
      else if (transition === 'expired')
        act(() => window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT)));
      else {
        if (transition === 'missing-session') vi.mocked(getSessionUser).mockResolvedValueOnce(null);
        else vi.mocked(getSessionUser).mockRejectedValueOnce(new Error('Unavailable'));
        fireEvent.click(screen.getByText('Refresh'));
      }
      await waitFor(() => expect(screen.getByTestId('account')).toHaveTextContent('signed-out'));
      // Already now: signing in clears once more.
      expect(appQueryClient.getQueryData(['private'])).toBeUndefined();
      load.mockReturnValueOnce(new Promise(() => {}));
      fireEvent.click(screen.getByText('Refresh'));
      await waitFor(() => expect(screen.getByTestId('account')).toHaveTextContent('alice'));
      expect(screen.getByTestId('cached')).toHaveTextContent('empty');
      expect(load).toHaveBeenCalledTimes(2);
    },
  );

  it('retains cached data when refreshing the same authenticated account', async () => {
    await open();
    fireEvent.click(screen.getByText('Refresh'));
    await act(async () => {});
    expect(screen.getByTestId('cached')).toHaveTextContent('Alice private data');
    expect(load).toHaveBeenCalledTimes(1);
  });

  it('retains cached data when signing out fails', async () => {
    await open();
    vi.mocked(endSession).mockRejectedValueOnce(new Error('Unavailable'));
    fireEvent.click(screen.getByText('Sign out'));
    await act(async () => {});
    expect(screen.getByTestId('account')).toHaveTextContent('alice');
    expect(screen.getByTestId('cached')).toHaveTextContent('Alice private data');
  });

  it('clears previous accounts and rejects a response from a superseded account', async () => {
    await open();
    const resolveBob = held<string>();
    load.mockReturnValueOnce(resolveBob.promise);
    vi.mocked(getSessionUser).mockResolvedValueOnce({ id: 'bob' });
    fireEvent.click(screen.getByText('Refresh'));
    await waitFor(() => expect(screen.getByTestId('account')).toHaveTextContent('bob'));
    expect(screen.getByTestId('cached')).toHaveTextContent('empty');
    const bobSignal = load.mock.calls[1][0];
    load.mockReturnValueOnce(new Promise(() => {}));
    fireEvent.click(screen.getByText('Refresh'));
    await waitFor(() => expect(screen.getByTestId('account')).toHaveTextContent('alice'));
    expect(bobSignal.aborted).toBe(true);
    expect(screen.getByTestId('cached')).toHaveTextContent('empty');
    await resolveBob.answer('Bob private data');
    expect(screen.getByTestId('cached')).toHaveTextContent('empty');
  });
});
