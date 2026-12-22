// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { clearAccountResources } from '@/components/features/profile/accountResource';
import {
  getAgentAdminSettings,
  setAgentAdminSettings,
  type AgentAdminSettings,
} from '@/lib/api/adminSettings';
import { getAdminQueueStatus } from '@/lib/api/queueStatus';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';

import { AdminNavigation } from './AdminNavigation';
import { ADMIN_QUEUE_REFRESH_MS, ADMIN_SETTINGS_REFRESH_MS, settingsChanged } from './adminReads';
import AdminLayout from './layout';
import ApplicationSettings from './settings/ApplicationSettings';
import { applicationSnapshot } from './settings/settingsTestFixtures';

const ADMIN = { allowed: true, permissions: ['agent.use', 'agent.admin'] };
const auth = vi.hoisted(() => ({ user: { id: 'admin-a', agent_access: {} as unknown } }));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { loading: false, user: auth.user } }),
}));
vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => auth.user.id,
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(),
  setAgentAdminSettings: vi.fn(),
}));

const readSettings = vi.mocked(getAgentAdminSettings);
const readQueue = vi.mocked(getAdminQueueStatus);
const saveSettings = vi.mocked(setAgentAdminSettings);

function settings(missing: string | null, over: Partial<AgentAdminSettings> = {}) {
  return applicationSnapshot({
    setup: {
      required: missing !== null,
      bootstrap_missing: [],
      groups: missing
        ? [{ key: missing, label: missing, required: true, needs_setup: true, missing: [] }]
        : [],
    },
    ...over,
  });
}

/** One admin page after another under the layout, as moving between them mounts them. */
function admin(page: React.ReactNode) {
  return <AdminLayout>{page}</AdminLayout>;
}
const overview = <AdminNavigation key="overview" current="overview" />;
const users = <AdminNavigation key="users" current="users" />;
const settingsPage = <ApplicationSettings key="settings" />;

const setupNotice = () => screen.findByText(/Administrator setup required/);
// The cache tells its views of an answer one timer later, which takes a millisecond here.
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms + 1));
const settle = () => pass(0);

function showTab(hidden: boolean) {
  Object.defineProperty(document, 'hidden', { configurable: true, value: hidden });
  document.dispatchEvent(new Event('visibilitychange'));
}

function editName(value: string) {
  fireEvent.click(screen.getByRole('button', { name: 'Edit Branding settings' }));
  fireEvent.change(screen.getByLabelText('Application name'), { target: { value } });
  fireEvent.click(screen.getByRole('button', { name: /Review/ }));
  return within(screen.getByRole('dialog'));
}

beforeEach(() => {
  auth.user = { id: 'admin-a', agent_access: ADMIN };
  readSettings.mockReset().mockResolvedValue(settings('Sign-in'));
  readQueue.mockReset().mockResolvedValue({ alarm: 'queue_not_starting', queue: { queued: 1 } });
  saveSettings.mockReset();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  Reflect.deleteProperty(document, 'hidden');
});

describe('the reads every admin page shares', () => {
  it('sends each once, and the next page shows the answers at once', async () => {
    const { rerender } = render(admin(overview));
    expect(await setupNotice()).toHaveTextContent('Sign-in');
    expect(await screen.findByText(/1 turn waiting/)).toBeVisible();

    rerender(admin(users));
    expect(screen.getByText(/Administrator setup required/)).toBeVisible();
    expect(screen.getByText(/1 turn waiting/)).toBeVisible();
    await act(async () => {});
    expect(readSettings).toHaveBeenCalledOnce();
    expect(readQueue).toHaveBeenCalledOnce();
  });

  it('goes on with a read when its page is left before the answer', async () => {
    const answer = deferred<AgentAdminSettings>();
    readSettings.mockReturnValue(answer.promise);
    const { rerender } = render(admin(overview));
    rerender(admin(users));
    expect(readSettings.mock.calls[0][0]?.aborted).toBe(false);
    answer.resolve(settings('Compute'));
    expect(await setupNotice()).toHaveTextContent('Compute');
    expect(readSettings).toHaveBeenCalledOnce();
  });

  it("reads again in the background, so another administrator's change shows", async () => {
    vi.useFakeTimers();
    render(admin(overview));
    await settle();
    readSettings.mockResolvedValue(settings(null, { revision: 2 }));
    readQueue.mockResolvedValue({ alarm: '', queue: {} });

    await pass(ADMIN_QUEUE_REFRESH_MS);
    expect(screen.queryByText(/turn waiting/)).not.toBeInTheDocument();
    expect(screen.getByText(/Administrator setup required/)).toBeVisible();
    expect(readSettings).toHaveBeenCalledOnce();

    await pass(ADMIN_SETTINGS_REFRESH_MS - ADMIN_QUEUE_REFRESH_MS);
    expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument();
    expect(readSettings).toHaveBeenCalledTimes(2);
  });

  it('reads nothing while the tab is hidden, and at once when it is shown again', async () => {
    vi.useFakeTimers();
    render(admin(overview));
    await settle();
    showTab(true);
    await pass(ADMIN_SETTINGS_REFRESH_MS);
    expect(readQueue).toHaveBeenCalledOnce();
    showTab(false);
    await settle();
    expect(readQueue).toHaveBeenCalledTimes(2);
    expect(readSettings).toHaveBeenCalledTimes(2);
  });

  it('keeps an answer when a later read fails, and empties it when one is refused', async () => {
    vi.useFakeTimers();
    render(admin(overview));
    await settle();
    readSettings.mockRejectedValueOnce(new APIError('INTERNAL_ERROR', 'Unavailable', 503));
    await pass(ADMIN_SETTINGS_REFRESH_MS);
    expect(screen.getByText(/Administrator setup required/)).toBeVisible();

    readSettings.mockRejectedValueOnce(new APIError('FORBIDDEN', 'Admins only', 403));
    await pass(ADMIN_SETTINGS_REFRESH_MS);
    expect(readSettings).toHaveBeenCalledTimes(3);
    expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument();
  });

  it('empties both when the account may no longer administer', async () => {
    const { rerender } = render(admin(overview));
    await setupNotice();
    auth.user = {
      id: 'admin-a',
      agent_access: { allowed: true, permissions: ['agent.use'] },
    };
    rerender(admin(overview));
    expect(screen.getByRole('heading', { name: 'Admin access required' })).toBeVisible();
    expect(appQueryClient.getQueryCache().getAll()).toEqual([]);
  });

  it("never shows one account the other's answer", async () => {
    const { rerender } = render(admin(overview));
    await setupNotice();
    readSettings.mockReturnValue(new Promise(() => {}));
    clearAccountResources();
    auth.user = { id: 'admin-b', agent_access: ADMIN };
    rerender(admin(users));
    expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument();
    expect(readSettings).toHaveBeenCalledTimes(2);
  });

  it('reads again at once after this tab changed the settings by another route', async () => {
    render(admin(overview));
    await setupNotice();
    readSettings.mockResolvedValue(settings(null, { revision: 2 }));
    act(() => settingsChanged('admin-a'));
    await waitFor(() =>
      expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument(),
    );
    expect(readSettings).toHaveBeenCalledTimes(2);
  });
});

describe('the settings editor beside them', () => {
  it('shows the shared answer at once, reads its own, and shares that', async () => {
    const { rerender } = render(admin(overview));
    await setupNotice();
    const own = deferred<AgentAdminSettings>();
    readSettings.mockReturnValue(own.promise);

    rerender(admin(settingsPage));
    expect(screen.getByText('Cloud Agent')).toBeVisible();
    expect(screen.queryByText('Loading application settings…')).not.toBeInTheDocument();
    expect(readSettings).toHaveBeenCalledTimes(2);
    await act(async () => own.resolve(settings('Compute', { revision: 2 })));

    rerender(admin(users));
    expect(screen.getByText(/Administrator setup required/)).toHaveTextContent('Compute');
    expect(readSettings).toHaveBeenCalledTimes(2);
  });

  it('applies a review only once its own read has confirmed the values shown', async () => {
    const { rerender } = render(admin(overview));
    await setupNotice();
    const own = deferred<AgentAdminSettings>();
    readSettings.mockReturnValue(own.promise);
    rerender(admin(settingsPage));

    const review = editName('New name');
    expect(review.getByRole('button', { name: 'Apply changes' })).toBeDisabled();
    await act(async () =>
      own.resolve(settings('Sign-in', { revision: 2, values: { 'site.app_name': 'Theirs' } })),
    );
    expect(await review.findByRole('alert')).toHaveTextContent('Settings changed after this');
    fireEvent.click(review.getByRole('button', { name: 'Back to editing' }));
    expect(screen.getByLabelText('Application name')).toHaveValue('New name');
    expect(saveSettings).not.toHaveBeenCalled();
  });

  it('shares a save at once, and no read from before it lands after it', async () => {
    const { rerender } = render(admin(settingsPage));
    await screen.findByText('Cloud Agent');
    const before = deferred<AgentAdminSettings>();
    readSettings.mockReturnValue(before.promise);
    fireEvent.click(screen.getByRole('button', { name: 'Refresh settings' }));
    saveSettings.mockResolvedValue(settings(null, { revision: 2 }));
    fireEvent.click(editName('New name').getByRole('button', { name: 'Apply changes' }));
    await screen.findByText('Branding settings saved.');

    rerender(admin(users));
    await act(async () => before.resolve(settings('Sign-in')));
    expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument();
    expect(readSettings).toHaveBeenCalledTimes(2);
  });

  it('reads again on the next page after a save whose outcome it does not know', async () => {
    const { rerender } = render(admin(settingsPage));
    await screen.findByText('Cloud Agent');
    saveSettings.mockReturnValue(new Promise(() => {}));
    fireEvent.click(editName('New name').getByRole('button', { name: 'Apply changes' }));
    readSettings.mockResolvedValue(settings(null, { revision: 2 }));

    rerender(admin(users));
    expect(saveSettings.mock.calls[0][2]?.aborted).toBe(true);
    await waitFor(() => expect(readSettings).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument(),
    );
  });

  it('keeps what a recovery token read out of the shared answers', async () => {
    render(<ApplicationSettings recoveryToken="recovery" />);
    expect(await screen.findByText('Cloud Agent')).toBeVisible();
    expect(readSettings).toHaveBeenCalledExactlyOnceWith(expect.any(AbortSignal), 'recovery');
    expect(appQueryClient.getQueryCache().getAll()).toEqual([]);
  });
});
