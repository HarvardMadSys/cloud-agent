// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { clearAccountResources } from '@/components/features/profile/accountResource';
import { getConfiguration, type Configuration } from '@/lib/api/adminConfiguration';
import { getAdminQueueStatus } from '@/lib/api/queueStatus';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';
import { configurationOf } from '@/test/settings';

import { ADMIN_UNANSWERED_CHANGE_MS } from './adminKept';
import { AdminNavigation } from './AdminNavigation';
import {
  ADMIN_QUEUE_REFRESH_MS,
  ADMIN_READ_LIMIT_MS,
  ADMIN_SETTINGS_REFRESH_MS,
  adminSettingsQuery,
  readAdminSettings,
  settingsChanged,
  settingsChangeFailed,
  useSettingsRevision,
} from './adminReads';
import AdminLayout from './layout';
import { configuration } from './reads/settings';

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
vi.mock('@/lib/api/adminConfiguration', () => ({ getConfiguration: vi.fn() }));

const readSettings = vi.mocked(getConfiguration);
const readQueue = vi.mocked(getAdminQueueStatus);
const CHECKED = '2026-01-01T00:00:00Z';

const groupOf = (label: string) => ({
  key: label,
  label,
  required: true,
  configured: false,
  needs_setup: true,
  missing: [],
});

function settings(
  missing: string | null,
  { revision = 1, ...over }: Partial<Configuration> & { revision?: number } = {},
): Configuration {
  return {
    ...configurationOf(),
    documents: { application: { revision, settings: {} } },
    setup: {
      required: missing !== null,
      bootstrap_missing: [],
      groups: missing === null ? [] : [groupOf(missing)],
    },
    ...over,
  };
}

/** One admin page after another under the layout, as moving between them mounts them. */
function admin(page: React.ReactNode) {
  return <AdminLayout>{page}</AdminLayout>;
}
const activity = <AdminNavigation key="activity" current="activity" />;
const users = <AdminNavigation key="users" current="users" />;

const setupNotice = () => screen.findByText(/Administrator setup required/);
// The cache tells its views of an answer one timer later, which takes a millisecond here.
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms + 1));
const settle = () => pass(0);

function showTab(hidden: boolean) {
  Object.defineProperty(document, 'hidden', { configurable: true, value: hidden });
  document.dispatchEvent(new Event('visibilitychange'));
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
    const answer = deferred<Configuration>();
    readSettings.mockReturnValue(answer.promise);
    const { rerender } = render(admin(activity));
    rerender(admin(users));
    expect(readSettings.mock.calls[0][0]?.aborted).toBe(false);
    answer.resolve(settings('Compute'));
    expect(await setupNotice()).toHaveTextContent('Compute');
    expect(readSettings).toHaveBeenCalledOnce();
  });

  it('sends one request for the settings with the pages that open with them', async () => {
    const answer = deferred<Configuration>();
    readSettings.mockReturnValue(answer.promise);
    const page = configuration.read('admin-a');
    render(admin(activity));
    answer.resolve(settings('Compute'));
    expect(await setupNotice()).toHaveTextContent('Compute');
    await expect(page).resolves.toEqual(settings('Compute'));
    await configuration.preload('admin-a');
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
    const left = appQueryClient.getQueryCache().getAll();
    expect(left.filter(({ state }) => state.data !== undefined)).toEqual([]);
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

/** As the settings pages do, under the notices. */
function ReadsRevision({ revision }: { revision?: number }) {
  useSettingsRevision(revision);
  return users;
}

describe('a change of the settings', () => {
  it('is read when a page has read a later revision, and no other', async () => {
    const { rerender } = render(admin(activity));
    await setupNotice();
    readSettings.mockResolvedValue(settings(null, { revision: 2 }));
    rerender(admin(<ReadsRevision revision={1} />));
    expect(readSettings).toHaveBeenCalledOnce();
    rerender(admin(<ReadsRevision revision={2} />));
    await waitFor(() =>
      expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument(),
    );
    expect(readSettings).toHaveBeenCalledTimes(2);
  });

  it('is taken from the page that has read it, without another request', async () => {
    const { rerender } = render(admin(activity));
    await setupNotice();
    configuration.keep('admin-a', settings(null, { revision: 3 }));
    rerender(admin(<ReadsRevision revision={3} />));
    await waitFor(() =>
      expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument(),
    );
    expect(readSettings).toHaveBeenCalledOnce();
  });

  it('is not taken from a page that shows an earlier revision', async () => {
    readSettings.mockResolvedValue(settings('Sign-in', { revision: 3 }));
    const { rerender } = render(admin(activity));
    await setupNotice();
    configuration.keep('admin-a', settings(null, { revision: 2 }));
    rerender(admin(<ReadsRevision revision={2} />));
    await act(async () => {});
    expect(await setupNotice()).toBeInTheDocument();
    expect(readSettings).toHaveBeenCalledOnce();
  });

  it('is read where the kept answer is older than the revision that the page has', async () => {
    const { rerender } = render(admin(activity));
    await setupNotice();
    readSettings.mockResolvedValue(settings(null, { revision: 5 }));
    configuration.keep('admin-a', settings('Email', { revision: 4 }));
    rerender(admin(<ReadsRevision revision={5} />));
    await waitFor(() =>
      expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument(),
    );
    expect(readSettings).toHaveBeenCalledTimes(2);
  });

  it('is read again later after a request whose outcome is not known', async () => {
    vi.useFakeTimers();
    render(admin(activity));
    await settle();
    // The server is still saving, so a read now would return the values from before.
    act(() => settingsChangeFailed('admin-a', new APIError('NETWORK_ERROR', 'Connection lost')));
    await settle();
    expect(readSettings).toHaveBeenCalledTimes(1);

    readSettings.mockResolvedValue(settings(null, { revision: 2 }));
    await pass(ADMIN_UNANSWERED_CHANGE_MS);
    expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument();
    expect(readSettings).toHaveBeenCalledTimes(2);
  });

  it('empties both answers when it is refused', async () => {
    render(admin(activity));
    await setupNotice();
    readSettings.mockReturnValue(new Promise(() => {}));
    readQueue.mockReturnValue(new Promise(() => {}));
    act(() => settingsChangeFailed('admin-a', new APIError('FORBIDDEN', 'Admins only', 403)));
    await waitFor(() =>
      expect(screen.queryByText(/Administrator setup required/)).not.toBeInTheDocument(),
    );
    expect(screen.queryByText(/1 turn waiting/)).not.toBeInTheDocument();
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
});
