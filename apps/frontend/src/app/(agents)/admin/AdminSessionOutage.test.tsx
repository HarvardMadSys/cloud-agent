// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// What an admin page shows when the session cannot be read, behind the real
// session gate: a service it cannot reach is tried again by itself, with the
// admin sections still on screen, and a refused session asks for sign-in.

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ProtectedRoute } from '@/components/features/auth/ProtectedRoute';
import { AuthProvider } from '@/components/providers/AuthProvider';
import { SiteConfigProvider } from '@/components/providers/SiteConfigProvider';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';
import { getAgentAdminSettings } from '@/lib/api/adminSettings';
import { getAdminQueueStatus } from '@/lib/api/queueStatus';
import { getSessionUser } from '@/lib/api/session';
import { APIError } from '@/lib/utils/errors';

import { AdminSessionOutage, RETRY_DELAYS_S, unreachable } from './AdminSessionOutage';

vi.mock('@/lib/api/session', () => ({ getSessionUser: vi.fn(), endSession: vi.fn() }));
vi.mock('@/lib/api/adminSettings', () => ({ getAgentAdminSettings: vi.fn() }));
vi.mock('@/lib/api/queueStatus', () => ({ getAdminQueueStatus: vi.fn() }));
vi.mock('next/navigation', async (importOriginal) => ({
  ...(await importOriginal<typeof import('next/navigation')>()),
  usePathname: () => '/admin/usage',
}));

const readSession = vi.mocked(getSessionUser);
const ADMIN = {
  id: 'admin-1',
  agent_access: { allowed: true, permissions: ['agent.use' as const, 'agent.admin' as const] },
};
const NO_ANSWER = new APIError('NETWORK_ERROR', 'Failed to fetch');
const UNAVAILABLE = new APIError('SERVICE_UNAVAILABLE', 'HTTP 503', 503);
const FORBIDDEN = new APIError('UNKNOWN_ERROR', 'Forbidden', 403);

function renderAdminPage(statusUrl = '') {
  const config = { branding: { ...NEUTRAL_SITE_CONFIG.branding, statusUrl } };
  render(
    <SiteConfigProvider config={config}>
      <AuthProvider>
        <ProtectedRoute unavailable={<AdminSessionOutage />}>
          <p>usage page</p>
        </ProtectedRoute>
      </AuthProvider>
    </SiteConfigProvider>,
  );
}

const sections = () => screen.getByRole('navigation', { name: 'Admin sections' });
/** Let the timers run `ms` and the reads they start settle. */
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

beforeEach(() => {
  vi.clearAllMocks();
  vi.useFakeTimers();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('a service the console cannot reach', () => {
  it('keeps the sections, tries again by itself, and opens the page when it answers', async () => {
    readSession.mockRejectedValueOnce(NO_ANSWER).mockRejectedValueOnce(UNAVAILABLE);
    renderAdminPage();
    await pass(0);

    expect(screen.getByRole('heading', { name: 'Cannot reach the Agent service' })).toBeVisible();
    expect(screen.getByRole('alert')).toHaveTextContent('the request got no answer');
    expect(screen.getByRole('alert')).toHaveTextContent('You do not need to sign in again.');
    expect(within(sections()).getByRole('link', { name: 'Usage' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(screen.getByText(/^Trying again in 2 s\./)).toBeVisible();
    expect(screen.queryByText('usage page')).not.toBeInTheDocument();

    await pass(1000);
    expect(screen.getByText(/^Trying again in 1 s\./)).toBeVisible();
    await pass(1000);
    expect(readSession).toHaveBeenCalledTimes(2);
    expect(screen.getByRole('alert')).toHaveTextContent('the request failed with HTTP 503');
    expect(screen.getByRole('status')).toHaveTextContent('Tried again 1 time.');
    expect(screen.getByText(/^Trying again in 4 s\./)).toBeVisible();

    // The next read waits for its answer with the sections still on screen.
    let answer!: (me: typeof ADMIN) => void;
    readSession.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    await pass(RETRY_DELAYS_S[1] * 1000);
    expect(readSession).toHaveBeenCalledTimes(3);
    expect(screen.getByText('Trying again now…')).toBeVisible();
    expect(sections()).toBeVisible();

    await act(async () => answer(ADMIN));
    expect(screen.getByText('usage page')).toBeVisible();
    expect(screen.queryByRole('navigation', { name: 'Admin sections' })).not.toBeInTheDocument();
  });

  it('waits longer after each try, up to 30 seconds', async () => {
    readSession.mockRejectedValue(UNAVAILABLE);
    renderAdminPage();
    await pass(0);
    for (const [index, delay] of [2, 4, 8, 15, 30, 30].entries()) {
      await pass(delay * 1000 - 1);
      expect(readSession).toHaveBeenCalledTimes(index + 1);
      await pass(1);
      expect(readSession).toHaveBeenCalledTimes(index + 2);
    }
    expect(screen.getByRole('status')).toHaveTextContent('Tried again 6 times.');
  });

  it('opens the page at once on Try again, and starts the waits over', async () => {
    readSession.mockRejectedValue(UNAVAILABLE);
    renderAdminPage();
    await pass(0);
    await pass(2000);
    await pass(4000);
    expect(readSession).toHaveBeenCalledTimes(3);
    expect(screen.getByText(/^Trying again in 8 s\./)).toBeVisible();

    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await pass(0);
    expect(readSession).toHaveBeenCalledTimes(4);
    expect(screen.getByText(/^Trying again in 2 s\./)).toBeVisible();

    readSession.mockResolvedValue(ADMIN);
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await pass(0);
    expect(screen.getByText('usage page')).toBeVisible();
  });

  it("links the deployment's status page only when it has one", async () => {
    readSession.mockRejectedValue(NO_ANSWER);
    renderAdminPage('https://status.example.org/');
    await pass(0);
    const link = screen.getByRole('link', { name: 'Service status' });
    expect(link).toHaveAttribute('href', 'https://status.example.org/');
    expect(link).toHaveAttribute('target', '_blank');
    cleanup();

    renderAdminPage();
    await pass(0);
    expect(screen.getByRole('heading', { name: 'Cannot reach the Agent service' })).toBeVisible();
    expect(screen.queryByRole('link', { name: 'Service status' })).not.toBeInTheDocument();
  });

  it('reads no admin settings or queue, and is marked English', async () => {
    readSession.mockRejectedValue(NO_ANSWER);
    renderAdminPage();
    await pass(0);
    expect(screen.getByRole('alert').closest('[lang]')).toHaveAttribute('lang', 'en');
    expect(getAgentAdminSettings).not.toHaveBeenCalled();
    expect(getAdminQueueStatus).not.toHaveBeenCalled();
  });
});

describe('a refused session', () => {
  it('says so, offers sign-in, and does not try again by itself', async () => {
    readSession.mockRejectedValue(FORBIDDEN);
    renderAdminPage('https://status.example.org/');
    await pass(0);

    expect(screen.getByRole('heading', { name: 'Session not accepted' })).toBeVisible();
    expect(screen.getByRole('alert')).toHaveTextContent(
      "refused this browser's session (HTTP 403)",
    );
    expect(screen.getByRole('link', { name: 'Sign in again' })).toHaveAttribute(
      'href',
      '/login?return_to=%2Fadmin%2Fusage',
    );
    expect(within(sections()).getByRole('link', { name: 'Usage' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(screen.queryByRole('link', { name: 'Service status' })).not.toBeInTheDocument();

    await pass(60_000);
    expect(readSession).toHaveBeenCalledTimes(1);

    readSession.mockResolvedValue(ADMIN);
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await pass(0);
    expect(screen.getByText('usage page')).toBeVisible();
  });
});

it.each([
  [null, true],
  [408, true],
  [429, true],
  [502, true],
  [503, true],
  [400, false],
  [403, false],
  [409, false],
])('counts a read failed with %s as unreachable: %s', (status, expected) => {
  expect(unreachable(status)).toBe(expected);
});
