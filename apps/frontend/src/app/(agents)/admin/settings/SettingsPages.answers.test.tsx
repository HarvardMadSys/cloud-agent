// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { openReview, saveBar, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import { SiteConfigProvider, useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { ToastProvider } from '@/components/providers/ToastProvider';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';
import * as api from '@/lib/api/adminConfiguration';
import { readAppearance } from '@/lib/api/siteAppearance';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { APIError } from '@/lib/utils/errors';
import { ADA, settingsServer } from '@/test/settings';

import { ConfigurationSetup } from './ConfigurationSetup';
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
vi.mock('@/lib/api/siteAppearance', () => ({ readAppearance: vi.fn() }));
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
const LOST = 'The answer was lost. The page shows what is stored now.';
const NOT_THERE = 'The answer was lost. The settings do not have all of these changes now.';
const UNREAD =
  'The answer was lost, and the settings cannot be read. The changes may have been saved.';
const noAnswer = () => new APIError('NETWORK_ERROR', 'Failed to fetch');

type Server = ReturnType<typeof settingsServer>;
type Sent = Parameters<Server['save']>[0];

async function open(server: Server, subject = 'general', page = <SettingsPages />) {
  read.mockImplementation(async () => server.read());
  history.mockImplementation(async (limit, document) => server.history(document, limit));
  save.mockImplementation(async (change) => server.save(change, ME));
  window.history.replaceState(null, '', `/admin/settings/${subject}`);
  render(
    <>
      {page}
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
  vi.restoreAllMocks();
  vi.resetAllMocks();
});

describe('a save whose answer was lost', () => {
  const CAUSES: [string, () => unknown][] = [
    ['no answer', noAnswer],
    ['the page of a proxy', () => new APIError('TIMEOUT_ERROR', 'HTTP 504', 504)],
    ['half an answer', () => new SyntaxError('Unexpected end of JSON input')],
  ];

  it.each(CAUSES)(
    'is said to be saved, with Undo, where it was made (%s)',
    async (_what, cause) => {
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
    },
  );

  it('is said to be saved once the page can read again', async () => {
    const server = settingsServer();
    await open(server);
    enter(NAME, 'Team Agent');
    losesAnswer((change) => server.save(change, ME));
    read.mockRejectedValueOnce(noAnswer());
    const dialog = await openReview();
    saveIn(dialog);
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(UNREAD);
    expect(screen.queryByText('1 setting saved')).toBeNull();
    await poll();
    await closed();
    expect(await screen.findByText('1 setting saved')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Undo' })).toBeVisible();
  });

  it('is said to be saved at the next read where the server was slower than the first', async () => {
    const server = settingsServer();
    await open(server);
    enter(NAME, 'Team Agent');
    let sent: Sent;
    losesAnswer((change) => (sent = change));
    const dialog = await openReview();
    saveIn(dialog);
    expect(await within(dialog).findByRole('alert')).toBeVisible();
    server.save(sent!, ME);
    await poll();
    await closed();
    expect(await screen.findByText('1 setting saved')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    expect(await screen.findByText('Changed back')).toBeVisible();
    expect(valueOf(server, NAME)).toBe('Cloud Agent');
  });

  it('claims nothing where somebody else saved the same value', async () => {
    const server = settingsServer();
    await open(server);
    enter(NAME, 'Team Agent');
    losesAnswer(() => elsewhere(server, { [NAME]: 'Team Agent' }));
    saveIn(await openReview());
    await closed();
    expect(await screen.findByText(LOST)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
    expect(screen.queryByText('1 setting saved')).toBeNull();
    expect(valueOf(server, NAME)).toBe('Team Agent');
  });

  it('claims nothing where my own older save is the one that has a record', async () => {
    const server = settingsServer();
    await open(server);
    enter(NAME, 'Team Agent');
    losesAnswer(() => {
      elsewhere(server, { [NAME]: 'Another' }, ME);
      elsewhere(server, { [NAME]: 'Team Agent' });
    });
    saveIn(await openReview());
    await closed();
    expect(await screen.findByText(LOST)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
  });

  it('claims nothing where a part of it has no record of mine', async () => {
    const server = settingsServer();
    await open(server);
    enter(NAME, 'Team Agent');
    enter(TEAM, 'Lab');
    losesAnswer(() => {
      elsewhere(server, { [NAME]: 'Team Agent' }, ME);
      elsewhere(server, { [TEAM]: 'Lab' });
    });
    saveIn(await openReview());
    await closed();
    expect(await screen.findByText(LOST)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
  });

  // The record names the administrator and not the tab. The value is the one that I wanted, I
  // saved it, and Undo is refused as ever where somebody has changed it since.
  it('takes the same change that I saved in another tab meanwhile for this one', async () => {
    const server = settingsServer({ [`application/${NAME}`]: { value: 'Lab Agent' } });
    await open(server);
    enter(NAME, 'Team Agent');
    losesAnswer(() => elsewhere(server, { [NAME]: 'Team Agent' }, ME));
    saveIn(await openReview());
    expect(await screen.findByText('1 setting saved')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    expect(await screen.findByText('Changed back')).toBeVisible();
    expect(valueOf(server, NAME)).toBe('Lab Agent');
  });

  it.each([
    ['is said to be saved', ME, '1 setting saved'],
    ['is not claimed without a record', ADA, LOST],
  ])('%s for the rest where one of its settings was edited since', async (_what, by, said) => {
    const server = settingsServer();
    await open(server);
    enter(NAME, 'Team Agent');
    enter(TEAM, 'Lab');
    let sent: Sent;
    losesAnswer((change) => (sent = change));
    const dialog = await openReview();
    saveIn(dialog);
    expect(await within(dialog).findByRole('alert')).toBeVisible();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    enter(NAME, 'Another name');
    server.save(sent!, by);
    await poll();
    expect(await screen.findByText(said)).toBeVisible();
    expect(within(saveBar()).getByText('1 unsaved change')).toBeVisible();
    expect(document.getElementById(`setting-${NAME}`)).toHaveValue('Another name');
    expect(document.getElementById(`setting-${TEAM}`)).toHaveValue('Lab');
  });

  describe('is forgotten', () => {
    const lose = async () => {
      const server = settingsServer();
      await open(server);
      enter(NAME, 'Team Agent');
      losesAnswer(() => undefined);
      const dialog = await openReview();
      saveIn(dialog);
      expect(await within(dialog).findByRole('alert')).toBeVisible();
      fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
      return server;
    };

    it.each([
      [
        'Discard',
        () => fireEvent.click(within(saveBar()).getByRole('button', { name: 'Discard' })),
      ],
      ['Undo', () => fireEvent.click(screen.getByRole('button', { name: 'Undo Service name' }))],
      ['another edit', () => enter(NAME, 'Another name')],
    ])('after %s', async (_what, forget) => {
      const server = await lose();
      forget();
      // Also where it is mine, from another tab: it is not the save that was lost.
      elsewhere(server, { [NAME]: 'Team Agent' }, ME);
      await poll();
      await act(async () => {});
      expect(server.savesOf('application')).toBe(1);
      expect(screen.queryByText('1 setting saved')).toBeNull();
      expect(screen.queryByText(LOST)).toBeNull();
    });

    it('after two minutes', async () => {
      const server = await lose();
      const now = Date.now();
      vi.spyOn(Date, 'now').mockImplementation(() => now + 121_000);
      elsewhere(server, { [NAME]: 'Team Agent' }, ME);
      await poll();
      expect(await screen.findByText(LOST)).toBeVisible();
      expect(screen.queryByText('1 setting saved')).toBeNull();
      expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
    });
  });

  describe('in administrator setup, which has no record of saves', () => {
    const setup = <ConfigurationSetup recoveryToken="t" onDenied={vi.fn()} />;

    it('is told as lost, with what is stored now', async () => {
      const server = settingsServer();
      await open(server, 'general', setup);
      enter(NAME, 'Team Agent');
      losesAnswer((change) => server.save(change));
      saveIn(await openReview());
      await closed();
      expect(await screen.findByText(LOST)).toBeVisible();
      expect(screen.queryByText('1 setting saved')).toBeNull();
      expect(document.getElementById(`setting-${NAME}`)).toHaveValue('Team Agent');
    });

    it('is not said to be shown where the settings could not be read again', async () => {
      const server = settingsServer();
      await open(server, 'general', setup);
      enter(NAME, 'Team Agent');
      losesAnswer(() => read.mockRejectedValue(noAnswer()));
      const dialog = await openReview();
      saveIn(dialog);
      expect(await within(dialog).findByRole('alert')).toHaveTextContent(UNREAD);
      expect(within(dialog).queryByText(LOST)).toBeNull();
    });

    it('keeps a secret that somebody has added meanwhile, which may be another one', async () => {
      const server = settingsServer({
        'application/accounts.email_provider': { value: 'smtp' },
        'application/accounts.smtp_host': { value: 'smtp.example.org' },
      });
      await open(server, 'general', setup);
      fireEvent.click(screen.getByRole('button', { name: 'Email and SMS' }));
      enterPassword();
      losesAnswer(() => elsewhere(server, { [PASSWORD]: 'theirs' }));
      const dialog = await openReview();
      saveIn(dialog);
      expect(await within(dialog).findByText(LOST)).toBeVisible();
      expect(dialog).toHaveAccessibleName('Review 1 change');
      expect(screen.queryByText('1 setting saved')).toBeNull();
    });
  });

  it.each(CAUSES)('keeps the changes where it was not made, and says so (%s)', async (_, cause) => {
    const server = settingsServer();
    await open(server);
    enter(NAME, 'Team Agent');
    losesAnswer(() => undefined, cause);
    const dialog = await openReview();
    saveIn(dialog);
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(NOT_THERE);
    await poll();
    expect(within(dialog).getByRole('alert')).toBeVisible();
    expect(dialog).toHaveAccessibleName('Review 1 change');
    expect(screen.queryByText('1 setting saved')).toBeNull();
    saveIn(dialog);
    await closed();
    expect(await screen.findByText('1 setting saved')).toBeVisible();
    expect(valueOf(server, NAME)).toBe('Team Agent');
  });

  it('does not say that the page shows all of it where a part is stored', async () => {
    const server = settingsServer();
    await open(server);
    enter(NAME, 'Team Agent');
    enter(TEAM, 'Lab');
    losesAnswer(() => elsewhere(server, { [NAME]: 'Team Agent' }));
    const dialog = await openReview();
    saveIn(dialog);
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(NOT_THERE);
    expect(dialog).toHaveTextContent('Organization name');
    expect(screen.queryByText(LOST)).toBeNull();
    expect(screen.queryByText(/^\d settings? saved/)).toBeNull();
  });

  it('keeps the words of a control plane that did answer', async () => {
    await open(settingsServer());
    enter(NAME, 'Team Agent');
    const words = 'The settings cannot be used now.';
    losesAnswer(
      () => undefined,
      () => new APIError('settings_unavailable', words, 503),
    );
    const dialog = await openReview();
    saveIn(dialog);
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(words);
  });

  it.each([
    ['which was made', (server: Server, change: Sent) => server.save(change, ME), 'Changed back'],
    ['which was not made', () => undefined, `Undo: ${NOT_THERE}`],
    ['which nothing tells', () => read.mockRejectedValue(noAnswer()), `Undo: ${UNREAD}`],
  ])('of Undo is told in the same way: %s', async (_what, made, said) => {
    const server = settingsServer();
    await open(server);
    enter(NAME, 'Team Agent');
    saveIn(await openReview());
    await closed();
    losesAnswer((change) => made(server, change));
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
    // Alone: that it was not changed back is not known.
    expect(await screen.findByText(said)).toBeVisible();
  });

  it('shows the new name of the service once a later read finds it', async () => {
    const { branding } = NEUTRAL_SITE_CONFIG;
    const config = { branding: { ...branding, appName: 'Cloud Agent' } };
    const Name = () => <p data-testid="name">{useSiteConfig().branding.appName}</p>;
    const server = settingsServer();
    await open(
      server,
      'general',
      <SiteConfigProvider config={config}>
        <Name />
        <SettingsPages />
      </SiteConfigProvider>,
    );
    // Nothing answers for a while.
    vi.mocked(readAppearance).mockRejectedValue(noAnswer());
    enter(NAME, 'Team Agent');
    losesAnswer((change) => {
      server.save(change, ME);
      read.mockRejectedValue(noAnswer());
    });
    const dialog = await openReview();
    saveIn(dialog);
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(UNREAD);
    read.mockImplementation(async () => server.read());
    await poll();
    expect(await screen.findByText('1 setting saved')).toBeVisible();
    expect(screen.getByTestId('name')).toHaveTextContent('Cloud Agent');
    // Not with the first read of the settings either, but with the next.
    vi.mocked(readAppearance).mockResolvedValue({
      branding: { ...config.branding, appName: 'Team Agent' },
    });
    await poll();
    await waitFor(() => expect(screen.getByTestId('name')).toHaveTextContent('Team Agent'));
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

  it('claims nothing where somebody else added the secret', async () => {
    const server = settingsServer({
      'application/accounts.smtp_host': { value: 'smtp.example.org' },
    });
    await open(server, 'messages');
    enterPassword();
    losesAnswer(() => elsewhere(server, { [PASSWORD]: 'theirs' }));
    const dialog = await openReview();
    saveIn(dialog);
    expect(await within(dialog).findByRole('alert')).toBeVisible();
    expect(dialog).toHaveAccessibleName('Review 1 change');
    expect(screen.queryByText('1 setting saved')).toBeNull();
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
