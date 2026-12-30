// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { openReview, saveBar, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import { ToastProvider } from '@/components/providers/ToastProvider';
import * as api from '@/lib/api/adminConfiguration';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { APIError } from '@/lib/utils/errors';
import { ADA, settingsServer } from '@/test/settings';

import { SettingsPages } from './SettingsPages';

vi.mock('next/navigation', async () => (await import('@/test/windowNavigation')).windowNavigation);
vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-a',
}));
vi.mock('@/lib/api/adminConfiguration', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminConfiguration')>()),
  getConfiguration: vi.fn(),
  saveConfiguration: vi.fn(),
  getRecentSaves: vi.fn(),
}));
const notRead = vi.hoisted(() => async () => Promise.reject(new Error('not part of this test')));
vi.mock('@/lib/api/adminSettings', () => ({ getAgentAdminSettings: notRead }));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getComputeServers: notRead,
  getCloudLabAutoscaling: notRead,
}));
vi.mock('@/lib/api/admin', async (original) => ({
  ...(await original<typeof import('@/lib/api/admin')>()),
  getAgentRunnerHosts: notRead,
}));
vi.mock('./ComputeSettings', () => ({ default: () => null }));

const read = vi.mocked(api.getConfiguration);
const save = vi.mocked(api.saveConfiguration);
const history = vi.mocked(api.getRecentSaves);

const ME: typeof ADA = { ...ADA, actor_account_id: 'admin-a', actor_label: 'Me' };
const NAME = 'site.app_name';
const TEAM = 'site.org_name';
const PASSWORD = 'accounts.smtp_password';
const noAnswer = () => new APIError('NETWORK_ERROR', 'Failed to fetch');

type Server = ReturnType<typeof settingsServer>;
type Sent = Parameters<Server['save']>[0];

async function open(server: Server, subject = 'general') {
  read.mockImplementation(async () => server.read());
  history.mockImplementation(async (limit, document) => server.history(document, limit));
  save.mockImplementation(async (change) => server.save(change, ME));
  window.history.replaceState(null, '', `/admin/settings/${subject}`);
  render(
    <>
      <SettingsPages />
      <ToastProvider />
    </>,
  );
  await act(async () => {});
}
/** The next save gets no answer; `made` is what became of it on the server. */
const losesAnswer = (made: (change: Sent) => void, cause: () => unknown = noAnswer) =>
  save.mockImplementationOnce(async (change) => {
    made(change);
    throw cause();
  });
const enter = (key: string, value: string) =>
  fireEvent.change(document.getElementById(`setting-${key}`)!, { target: { value } });
const enterPassword = () => {
  const row = document.querySelector<HTMLElement>(`[data-setting="application//${PASSWORD}"]`)!;
  fireEvent.click(within(row).getByRole('button', { name: /^(Add|Replace)/ }));
  enter(PASSWORD, 'mine');
};
const elsewhere = (server: Server, changes: Record<string, unknown>, by = ADA) =>
  server.save({ documents: [{ document: 'application', reviewed_revision: 0, changes }] }, by);
const poll = async () => {
  fireEvent.click(screen.getAllByRole('button', { name: 'Refresh settings', hidden: true })[0]);
  await act(async () => {});
};
const valueOf = (server: Server, key: string) =>
  server.read().documents.application!.settings[key].value;
const closed = () => waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());

beforeEach(() => appQueryClient.clear());
afterEach(() => {
  act(() => toast.remove());
  cleanup();
  vi.resetAllMocks();
});

describe('a save whose answer was lost', () => {
  it.each([
    ['no answer', noAnswer],
    ['the page of a proxy', () => new APIError('TIMEOUT_ERROR', 'HTTP 504', 504)],
    ['half an answer', () => new SyntaxError('Unexpected end of JSON input')],
  ])('is said to be saved, with Undo, where it was made (%s)', async (_what, cause) => {
    const server = settingsServer({ [`application/${NAME}`]: { value: 'Lab Agent' } });
    await open(server);
    enter(NAME, 'Team Agent');
    enter(TEAM, 'Lab');
    losesAnswer((change) => server.save(change, ME), cause);
    saveIn(await openReview());
    await closed();
    expect(await screen.findByText('2 settings saved')).toBeVisible();
    expect(saveBar()).toHaveAttribute('inert');
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    expect(await screen.findByText('Changed back')).toBeVisible();
    expect([valueOf(server, NAME), valueOf(server, TEAM)]).toEqual(['Lab Agent', '']);
  });

  it('is said to be saved once the page can read again', async () => {
    const server = settingsServer();
    await open(server);
    enter(NAME, 'Team Agent');
    losesAnswer((change) => server.save(change, ME));
    read.mockRejectedValueOnce(noAnswer());
    const dialog = await openReview();
    saveIn(dialog);
    expect(await within(dialog).findByRole('alert')).toBeVisible();
    expect(screen.queryByText('1 setting saved')).toBeNull();
    await poll();
    await closed();
    expect(await screen.findByText('1 setting saved')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Undo' })).toBeVisible();
  });

  it('keeps the changes and the error where it was not made', async () => {
    const server = settingsServer();
    await open(server);
    enter(NAME, 'Team Agent');
    losesAnswer(() => undefined);
    const dialog = await openReview();
    saveIn(dialog);
    expect(await within(dialog).findByRole('alert')).toBeVisible();
    await poll();
    expect(within(dialog).getByRole('alert')).toBeVisible();
    expect(dialog).toHaveAccessibleName('Review 1 change');
    expect(screen.queryByText('1 setting saved')).toBeNull();
    saveIn(dialog);
    await closed();
    expect(await screen.findByText('1 setting saved')).toBeVisible();
    expect(valueOf(server, NAME)).toBe('Team Agent');
  });

  it('asks about a value that somebody else changed after it, in place of the error', async () => {
    const server = settingsServer();
    await open(server);
    enter(NAME, 'Team Agent');
    enter(TEAM, 'Lab');
    losesAnswer((change) => {
      server.save(change, ME);
      elsewhere(server, { [TEAM]: 'Theirs' });
    });
    const dialog = await openReview();
    saveIn(dialog);
    expect(await within(dialog).findByRole('button', { name: 'Keep mine' })).toBeVisible();
    expect(dialog).toHaveAccessibleName('Review 1 change');
    expect(dialog).toHaveTextContent('This was changed to Theirs meanwhile.');
    expect(within(dialog).queryByRole('alert')).toBeNull();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Keep mine' }));
    saveIn(dialog);
    await closed();
    expect(valueOf(server, TEAM)).toBe('Lab');
  });

  describe('of a secret that was set before', () => {
    const states = {
      'application/accounts.smtp_host': { value: 'smtp.example.org' },
      [`application/${PASSWORD}`]: { configured: true },
    };

    it('is told by the record of it', async () => {
      const server = settingsServer(states);
      await open(server, 'messages');
      enterPassword();
      losesAnswer((change) => server.save(change, ME));
      saveIn(await openReview());
      await closed();
      expect(await screen.findByText('1 setting saved')).toBeVisible();
      expect(saveBar()).toHaveAttribute('inert');
      expect(save).toHaveBeenCalledOnce();
    });

    it.each([
      ['was not made', () => undefined],
      ['somebody else replaced it', (server: Server) => elsewhere(server, { [PASSWORD]: 'x' })],
      ['I replaced it before', () => undefined, { [PASSWORD]: 'older' }],
    ])('is kept where the save is not known to be made: %s', async (_why, made, before?) => {
      const server = settingsServer(states);
      if (before) elsewhere(server, before, ME);
      await open(server, 'messages');
      enterPassword();
      losesAnswer(() => made(server));
      const dialog = await openReview();
      saveIn(dialog);
      expect(await within(dialog).findByRole('alert')).toBeVisible();
      expect(dialog).toHaveAccessibleName('Review 1 change');
      expect(screen.queryByText('1 setting saved')).toBeNull();
    });
  });
});

describe('a read that is refused', () => {
  const refuse = async (status: number) => {
    const server = settingsServer();
    await open(server);
    enter(NAME, 'Team Agent');
    read.mockRejectedValue(new APIError('REFUSED', 'Refused.', status));
    await poll();
  };

  it('says that the access is gone, and what was not saved', async () => {
    await refuse(403);
    expect(screen.getByText('Admin access required')).toBeVisible();
    expect(
      screen.getByText(
        'You no longer have administrator access. Your changes were not saved: Service name.',
      ),
    ).toBeVisible();
  });

  it('is no missing right where the session ended', async () => {
    await refuse(401);
    expect(screen.queryByText('Admin access required')).toBeNull();
    expect(document.getElementById(`setting-${NAME}`)).toHaveValue('Team Agent');
  });
});
