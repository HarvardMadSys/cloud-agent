// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { openReview, saveBar, saveIn } from '@/components/features/admin/values/editingTestHelpers';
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
import {
  ADMIN_QUEUE_REFRESH_MS,
  ADMIN_READ_LIMIT_MS,
  ADMIN_SETTINGS_REFRESH_MS,
  ADMIN_UNANSWERED_CHANGE_MS,
  adminSettingsQuery,
  readAdminSettings,
  settingsChanged,
} from './adminReads';
import AdminLayout from './layout';
import ApplicationSettings from './settings/ApplicationSettings';
import { applicationSnapshot } from './settings/settingsTestFixtures';

const ADMIN = { allowed: true, permissions: ['agent.use', 'agent.admin'] };
const auth = vi.hoisted(() => ({ user: { id: 'admin-a', agent_access: {} as unknown } }));
// Tested in `adminPreload.test.tsx`; here it would read once the test is over.
vi.mock('./usePreloadedAdminPages', () => ({ usePreloadedAdminPages: vi.fn() }));
vi.mock('@/components/providers', async (original) => ({
  ...(await original<typeof import('@/components/providers')>()),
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
const CHECKED = '2026-01-01T00:00:00Z';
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
const activity = <AdminNavigation key="activity" current="activity" />;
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

const settingsShown = () => screen.findByDisplayValue('Cloud Agent');

async function reviewName(value: string) {
  fireEvent.change(await settingsShown(), { target: { value } });
  return openReview();
}
/** For the tests with a clock of their own, in which nothing can be waited for. */
async function saveName(value: string) {
  fireEvent.change(screen.getByLabelText('Application name'), { target: { value } });
  fireEvent.click(within(saveBar()).getByRole('button', { name: 'Review' }));
  await settle();
  saveIn(screen.getByRole('dialog', { name: 'Review 1 change' }));
}

beforeEach(() => {
  auth.user = { id: 'admin-a', agent_access: ADMIN };
  readSettings.mockReset().mockResolvedValue(settings('Sign-in'));
  readQueue.mockReset().mockResolvedValue({
    alarm: 'queue_not_starting',
    queue: { queued: 1 },
    servers_to_update: [],
    removed_servers: [],
    checked_at: CHECKED,
  });
  saveSettings.mockReset();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  Reflect.deleteProperty(document, 'hidden');
});

describe('the reads every admin page shares', () => {
  it('sends each once, and the next page shows the answers at once', async () => {
    const { rerender } = render(admin(activity));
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
    const { rerender } = render(admin(activity));
    rerender(admin(users));
    expect(readSettings.mock.calls[0][0]?.aborted).toBe(false);
    answer.resolve(settings('Compute'));
    expect(await setupNotice()).toHaveTextContent('Compute');
    expect(readSettings).toHaveBeenCalledOnce();
  });

  it("reads again in the background, so another administrator's change shows", async () => {
    vi.useFakeTimers();
    render(admin(activity));
    await settle();
    readSettings.mockResolvedValue(settings(null, { revision: 2 }));
    readQueue.mockResolvedValue({
      alarm: '',
      queue: {},
      servers_to_update: [],
      removed_servers: [],
      checked_at: CHECKED,
    });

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
    render(admin(activity));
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
    render(admin(activity));
    await settle();
    readSettings.mockRejectedValueOnce(new APIError('INTERNAL_ERROR', 'Unavailable', 503));
    await pass(ADMIN_SETTINGS_REFRESH_MS);
    expect(screen.getByText(/Administrator setup required/)).toBeVisible();

    readSettings.mockRejectedValueOnce(new APIError('FORBIDDEN', 'Admins only', 403));
    await pass(ADMIN_SETTINGS_REFRESH_MS);
    expect(readSettings).toHaveBeenCalledTimes(3);
    expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument();
  });

  it('gives up a read that never ends, and reads again in its turn', async () => {
    vi.useFakeTimers();
    readQueue.mockReturnValueOnce(new Promise(() => {}));
    render(admin(activity));
    await pass(ADMIN_READ_LIMIT_MS);
    expect(readQueue).toHaveBeenCalledOnce();
    expect(readQueue.mock.calls[0][0]?.aborted).toBe(true);
    await pass(ADMIN_QUEUE_REFRESH_MS);
    expect(readQueue).toHaveBeenCalledTimes(2);
    expect(screen.getByText(/1 turn waiting/)).toBeVisible();
  });

  it('empties both when the account may no longer administer', async () => {
    const { rerender } = render(admin(activity));
    await setupNotice();
    auth.user = {
      id: 'admin-a',
      agent_access: { allowed: true, permissions: ['agent.use'] },
    };
    rerender(admin(activity));
    expect(screen.getByRole('heading', { name: 'Admin access required' })).toBeVisible();
    expect(appQueryClient.getQueryCache().getAll()).toEqual([]);
  });

  it("never shows one account the other's answer", async () => {
    const { rerender } = render(admin(activity));
    await setupNotice();
    readSettings.mockReturnValue(new Promise(() => {}));
    clearAccountResources();
    auth.user = { id: 'admin-b', agent_access: ADMIN };
    rerender(admin(users));
    expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument();
    expect(readSettings).toHaveBeenCalledTimes(2);
  });

  it('reads again at once after this tab changed the settings by another route', async () => {
    render(admin(activity));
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
    const { rerender } = render(admin(activity));
    await setupNotice();
    const own = deferred<AgentAdminSettings>();
    readSettings.mockReturnValue(own.promise);

    rerender(admin(settingsPage));
    expect(screen.getByDisplayValue('Cloud Agent')).toBeVisible();
    expect(screen.queryByText('Loading application settings…')).not.toBeInTheDocument();
    expect(readSettings).toHaveBeenCalledTimes(2);
    await act(async () => own.resolve(settings('Compute', { revision: 2 })));

    rerender(admin(users));
    expect(screen.getByText(/Administrator setup required/)).toHaveTextContent('Compute');
    expect(readSettings).toHaveBeenCalledTimes(2);
  });

  it('asks in the review when its own read shows another value than the shared answer', async () => {
    const { rerender } = render(admin(activity));
    await setupNotice();
    const own = deferred<AgentAdminSettings>();
    readSettings.mockReturnValue(own.promise);
    rerender(admin(settingsPage));

    const review = await reviewName('New name');
    await act(async () =>
      own.resolve(settings('Sign-in', { revision: 2, values: { 'site.app_name': 'Theirs' } })),
    );
    expect(await within(review).findByText('This was changed to Theirs meanwhile.')).toBeVisible();
    expect(saveSettings).not.toHaveBeenCalled();
  });

  it('saves on the shared answer only what the server accepts at its revision', async () => {
    const { rerender } = render(admin(activity));
    await setupNotice();
    readSettings.mockRejectedValue(new APIError('INTERNAL_ERROR', 'Settings unavailable', 503));
    rerender(admin(settingsPage));
    await screen.findByText(/Could not refresh/);
    saveSettings.mockRejectedValue(new APIError('UNKNOWN_ERROR', 'Settings changed.', 409));
    const review = await reviewName('New name');
    saveIn(review);
    expect(await within(review).findByRole('alert')).toHaveTextContent('Settings unavailable');

    const now = settings('Sign-in', { revision: 2 });
    readSettings.mockResolvedValue(now);
    saveSettings.mockImplementation(async (_values, revision) => {
      if (revision !== 2) throw new APIError('UNKNOWN_ERROR', 'Settings changed.', 409);
      return { ...now, revision: 3 };
    });
    saveIn(review);
    await waitFor(() => expect(review).not.toBeInTheDocument());
    expect(screen.queryByText(/Could not refresh/)).not.toBeInTheDocument();
  });

  it('reads its own settings also after the clock was set back', async () => {
    const { queryKey } = adminSettingsQuery('admin-a');
    const later = Date.now() + ADMIN_SETTINGS_REFRESH_MS;
    appQueryClient.setQueryData(queryKey, settings('Email'), { updatedAt: later });
    const answer = settings(null, { revision: 9 });
    readSettings.mockResolvedValue(answer);
    await expect(
      readAdminSettings(appQueryClient, 'admin-a', new AbortController().signal),
    ).resolves.toEqual(answer);
    expect(readSettings).toHaveBeenCalledTimes(1);
  });

  it('reads again when a change made elsewhere drops its own read', async () => {
    const { rerender } = render(admin(activity));
    await setupNotice();
    readSettings.mockReturnValue(new Promise(() => {}));
    rerender(admin(settingsPage));
    const after = deferred<AgentAdminSettings>();
    readSettings.mockReturnValue(after.promise);
    // As when a pgAdmin setup ends that its page has left.
    await act(async () => settingsChanged('admin-a'));

    await act(async () =>
      after.resolve(settings('Sign-in', { values: { 'site.app_name': 'Newer name' } })),
    );
    expect(await screen.findByDisplayValue('Newer name')).toBeVisible();
    expect(readSettings).toHaveBeenCalledTimes(3);
  });

  it('shares a save at once, and no read from before it lands after it', async () => {
    const { rerender } = render(admin(settingsPage));
    await settingsShown();
    const before = deferred<AgentAdminSettings>();
    readSettings.mockReturnValue(before.promise);
    fireEvent.click(screen.getByRole('button', { name: 'Refresh settings' }));
    saveSettings.mockResolvedValue(settings(null, { revision: 2 }));
    const review = await reviewName('New name');
    saveIn(review);
    await waitFor(() => expect(review).not.toBeInTheDocument());

    rerender(admin(users));
    await act(async () => before.resolve(settings('Sign-in')));
    expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument();
    expect(readSettings).toHaveBeenCalledTimes(2);
  });

  it('goes on with a save whose page is left, and shares its answer', async () => {
    const { rerender } = render(admin(settingsPage));
    const review = await reviewName('New name');
    const save = deferred<AgentAdminSettings>();
    saveSettings.mockReturnValue(save.promise);
    saveIn(review);
    rerender(admin(users));
    expect(screen.getByText(/Administrator setup required/)).toBeVisible();
    await act(async () => save.resolve(settings(null, { revision: 2 })));
    await waitFor(() =>
      expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument(),
    );
  });

  it('reads again later after a save that lost its connection, whose outcome it does not know', async () => {
    vi.useFakeTimers();
    render(admin(settingsPage));
    await settle();
    // The server is still saving, so a read now would return the values from before.
    saveSettings.mockRejectedValue(new APIError('NETWORK_ERROR', 'Connection lost'));
    await saveName('New name');
    await settle();
    expect(readSettings).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/Administrator setup required/)).toBeVisible();

    readSettings.mockResolvedValue(settings(null, { revision: 2 }));
    await pass(ADMIN_UNANSWERED_CHANGE_MS);
    expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument();
    expect(readSettings).toHaveBeenCalledTimes(2);
  });

  it('does not keep a read answered during a save that then fails', async () => {
    render(admin(settingsPage));
    const review = await reviewName('New name');
    const save = deferred<AgentAdminSettings>();
    saveSettings.mockReturnValue(save.promise);
    saveIn(review);
    await waitFor(() => expect(saveSettings).toHaveBeenCalled());
    const query = adminSettingsQuery('admin-a');
    await act(async () => {
      await appQueryClient.query({ ...query, staleTime: 0 });
    });
    expect(appQueryClient.getQueryState(query.queryKey)?.isInvalidated).toBe(false);

    readSettings.mockResolvedValue(settings(null, { revision: 2 }));
    await act(async () => save.reject(new APIError('INTERNAL_ERROR', 'Not saved', 500)));
    await waitFor(() =>
      expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument(),
    );
  });

  it('keeps nothing of a save that ends after its session did', async () => {
    render(admin(settingsPage));
    const review = await reviewName('New name');
    const save = deferred<AgentAdminSettings>();
    saveSettings.mockReturnValue(save.promise);
    saveIn(review);
    cleanup();
    clearAccountResources();
    await act(async () => save.resolve(settings(null, { revision: 2 })));
    expect(appQueryClient.getQueryCache().getAll()).toEqual([]);
  });

  it('empties both answers when a save is refused', async () => {
    const { rerender } = render(admin(settingsPage));
    const review = await reviewName('New name');
    expect(screen.getByText(/Sign-in/)).toBeVisible();
    saveSettings.mockRejectedValue(new APIError('FORBIDDEN', 'Admins only', 403));
    saveIn(review);
    expect(await screen.findByText('Admin access required.')).toBeVisible();

    readSettings.mockReturnValue(new Promise(() => {}));
    readQueue.mockReturnValue(new Promise(() => {}));
    rerender(admin(users));
    expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument();
    expect(screen.queryByText(/1 turn waiting/)).not.toBeInTheDocument();
  });

  it('keeps what a recovery token read out of the shared answers', async () => {
    render(<ApplicationSettings recoveryToken="recovery" />);
    expect(await settingsShown()).toBeVisible();
    expect(readSettings).toHaveBeenCalledExactlyOnceWith(expect.any(AbortSignal), 'recovery');
    expect(appQueryClient.getQueryCache().getAll()).toEqual([]);
  });
});
