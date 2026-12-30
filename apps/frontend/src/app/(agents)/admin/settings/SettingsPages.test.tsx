// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { openReview, saveBar, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import { SiteConfigProvider, useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { ToastProvider } from '@/components/ui/ToastProvider';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';
import * as api from '@/lib/api/adminConfiguration';
import { getAgentRunnerHosts } from '@/lib/api/admin';
import { readAppearance } from '@/lib/api/siteAppearance';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { APIError } from '@/lib/utils/errors';
import { runnerHost } from '@/test/runnerHost';
import { runnerPool } from '@/test/runnerPool';
import { SETTINGS_PAGES, settingsServer } from '@/test/settings';

import { openAbout } from '../aboutTestFixtures';
import { ConfigurationSetup } from './ConfigurationSetup';
import { moveInSettings } from './moveInSettings';
import { SettingsPages } from './SettingsPages';
import { valueOnScreen } from './valuesOnScreen';

vi.mock('next/navigation', async () => (await import('@/test/windowNavigation')).windowNavigation);
vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-a',
}));
vi.mock('@/lib/api/adminConfiguration', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminConfiguration')>()),
  getConfiguration: vi.fn(),
  saveConfiguration: vi.fn(),
  getRecentSaves: vi.fn(async () => ({ changes: [], next_before: null })),
  getSettingHistory: vi.fn(async () => ({ changes: [], next_before: null })),
  sendTestAlert: vi.fn(),
}));
vi.mock('@/lib/api/siteAppearance', () => ({ readAppearance: vi.fn() }));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getComputeServers: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
  getComputeConnections: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
  getComputeAutomaticSetup: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
  getComputeSetups: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
  getComputeProviders: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
  getCloudLabAutoscaling: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
}));
vi.mock('@/lib/api/accountAdmin', async (original) => ({
  ...(await original<typeof import('@/lib/api/accountAdmin')>()),
  getGitHubTokens: vi.fn(async () => ({ users: 12 })),
}));
vi.mock('@/lib/api/admin', async (original) => ({
  ...(await original<typeof import('@/lib/api/admin')>()),
  getAgentRunnerHosts: vi.fn(),
  listAdminAuditLog: vi.fn(async () => ({ entries: [], next_before_id: null })),
}));

const read = vi.mocked(api.getConfiguration);
const save = vi.mocked(api.saveConfiguration);
const LONG_PROBLEM = 'The stored value could not be decrypted.';

/** The page at `address`, over a server that has `states` saved. */
async function open(address: string, server = settingsServer(), page = <SettingsPages />) {
  read.mockImplementation(async () => server.read());
  save.mockImplementation(async (change) => {
    const settings = server.changedSince(change);
    if (settings.length) {
      throw new APIError(api.CONFIGURATION_CHANGED, 'Changed meanwhile.', 409, { settings });
    }
    return server.save(change);
  });
  window.history.replaceState(null, '', address);
  const view = render(
    <>
      {page}
      <ToastProvider />
    </>,
  );
  await waitFor(() => expect(read).toHaveBeenCalled());
  // The rows of Servers and Auto-scaling have a file of their own.
  await act(() => vi.dynamicImportSettled());
  return view;
}

const at = () => `${window.location.pathname}${window.location.hash}`;
const heading = (name: string | RegExp) => screen.getByRole('heading', { level: 2, name });
const row = (id: string) =>
  document.querySelector<HTMLElement>(`[data-setting="${id.replace('/', '//')}"]`);
const control = (key: string) => document.getElementById(`setting-${key}`)!;
const rail = () => screen.getByRole('navigation', { name: 'Settings' });

beforeEach(() => {
  appQueryClient.clear();
  read.mockReset();
  save.mockReset();
  vi.mocked(getAgentRunnerHosts).mockResolvedValue(
    runnerPool({ hosts: [runnerHost({ host: 'runner-a' })] }),
  );
});
afterEach(() => {
  act(() => toast.remove());
  cleanup();
});

it("counts the users who connect again in the review of GitHub's address", async () => {
  await open('/admin/settings/integrations');
  const address = 'https://github-proxy.example.org';
  fireEvent.change(control('github_api_url'), { target: { value: address } });
  const dialog = await openReview();
  expect(await within(dialog).findByText(/^12 users have to connect GitHub again/)).toBeVisible();
});

describe('the settings pages', () => {
  for (const page of SETTINGS_PAGES)
    it(`shows every setting that ${page.key} publishes, under one of its conditions`, async () => {
      const seen = new Set<string>();
      const conditions = page.groups.flatMap(({ when, settings }) =>
        when.map((all) =>
          Object.fromEntries(
            Object.entries(all).map(([name, value]) => [
              `${settings[0].document}/${name}`,
              { value },
            ]),
          ),
        ),
      );
      for (const states of [{}, ...conditions]) {
        const view = await open(`/admin/settings/${page.key}`, settingsServer(states));
        const look = () => {
          const lines = view.container.querySelectorAll('[data-setting]');
          lines.forEach((line) => seen.add(line.getAttribute('data-setting')!.replace('//', '/')));
        };
        look();
        const folded = view.container.querySelectorAll('[aria-expanded="false"]');
        folded.forEach((group) => fireEvent.click(group));
        look();
        view.unmount();
        appQueryClient.clear();
      }
      const published = page.groups.flatMap(({ settings }) =>
        settings.map((one) => `${one.document}/${one.key}`),
      );
      expect([...seen].sort()).toEqual(published.sort());
    });

  it("names the subject in the browser's tab before the settings, and only them over all of them", async () => {
    await open('/admin/settings/sign-in');
    expect(document.title).toMatch(/^Sign-in · Settings · Admin/);
    cleanup();
    await open('/admin/settings');
    expect(document.title).toMatch(/^Settings · Admin/);
  });

  it('says where a key is that the deployment mounts, and that it stays without the saved one', async () => {
    const source = "Set by this deployment's key file. Change it there, or save another one here.";
    const deployment = { value: 'From a file', source };
    const key = 'application/github_app_private_key';
    const server = settingsServer({ [key]: { configured: true, deployment } });
    await open('/admin/settings/integrations', server);
    expect(row(key)).toHaveTextContent(/SetReplace$/);
    fireEvent.click(within(openAbout('Private key')).getByRole('button', { name: 'Remove' }));
    const dialog = await openReview();
    expect(dialog).toHaveTextContent(/Private keyFromSettoFrom a file/);
    expect(dialog).not.toHaveTextContent('may stop working');
    cleanup();
    appQueryClient.clear();
    await open('/admin/settings/integrations', settingsServer({ [key]: { deployment } }));
    expect(row(key)).toHaveTextContent(`${source}From a fileReplace`);
  });

  it('shows a new name of the service beside the page without a reload', async () => {
    const branding = { ...NEUTRAL_SITE_CONFIG.branding, appName: 'Cloud Agent' };
    const Name = () => <p data-testid="name">{useSiteConfig().branding.appName}</p>;
    const beside = (
      <SiteConfigProvider config={{ branding }}>
        <Name />
        <SettingsPages />
      </SiteConfigProvider>
    );
    vi.mocked(readAppearance).mockResolvedValue({
      branding: { ...branding, appName: 'Lab Agent' },
    });
    await open('/admin/settings/general', undefined, beside);
    fireEvent.change(control('site.app_name'), { target: { value: 'Lab Agent' } });
    saveIn(await openReview());
    await waitFor(() => expect(screen.getByTestId('name')).toHaveTextContent('Lab Agent'));

    fireEvent.click(within(rail()).getByRole('link', { name: 'Tasks' }));
    fireEvent.change(control('turns.max_running_per_user'), { target: { value: '7' } });
    saveIn(await openReview());
    await waitFor(() => expect(save).toHaveBeenCalledTimes(2));
    expect(readAppearance).toHaveBeenCalledTimes(1);
  });

  it('moves between subjects without losing a change or asking again', async () => {
    await open('/admin/settings/general');
    expect(heading(/^General/)).toBeVisible();
    // The notices of the admin pages read the settings too.
    const reads = read.mock.calls.length;
    fireEvent.change(control('site.app_name'), { target: { value: 'Lab Agent' } });
    fireEvent.click(within(rail()).getByRole('link', { name: 'Tasks' }));
    expect(at()).toBe('/admin/settings/tasks');
    expect(heading(/^Tasks/)).toBeVisible();
    expect(row('application/site.app_name')).toBeNull();
    fireEvent.click(within(rail()).getByRole('link', { name: /General.*1 not saved/ }));
    expect(control('site.app_name')).toHaveValue('Lab Agent');
    expect(read).toHaveBeenCalledTimes(reads);
  });

  it('gives the focus to the heading of the page that the search of the console leads to', async () => {
    await open('/admin/settings/general');
    const find = screen.getByRole('searchbox', { name: 'Find a setting' });
    const lead = (href: string) =>
      act(() => {
        find.focus();
        expect(moveInSettings(href)).toBe(true);
      });
    lead('/admin/settings/tasks');
    expect(heading(/^Tasks/)).toHaveFocus();
    // To the page on screen as well.
    lead('/admin/settings/tasks');
    expect(heading(/^Tasks/)).toHaveFocus();
    lead('/admin/settings');
    expect(screen.getByRole('heading', { level: 1, name: 'Settings' })).toHaveFocus();
    // A setting takes it itself.
    lead('/admin/settings/general#site.app_name');
    await waitFor(() => expect(control('site.app_name')).toHaveFocus());
    expect(moveInSettings('/admin/servers')).toBe(false);
  });

  it('tells the search of the console what is not saved, while they are on screen', async () => {
    const provider = { document: 'application', key: 'accounts.email_provider' };
    await open('/admin/settings/messages');
    expect(valueOnScreen(provider)).toBe('smtp');
    chooseOption(control(provider.key), 'Tencent SES');
    expect(valueOnScreen(provider)).toBe('tencent_ses');
    cleanup();
    expect(valueOnScreen(provider)).toBeUndefined();
  });

  it('opens a link to a setting of another subject, in a folded group too', async () => {
    const page = SETTINGS_PAGES.find(({ groups }) =>
      groups.some(({ advanced, when }) => advanced && !when.length),
    )!;
    const { document: name, key } = page.groups.find(
      ({ advanced, when }) => advanced && !when.length,
    )!.settings[0];
    await open(`/admin/settings#application-setting-${key}`);
    await waitFor(() => expect(row(`${name}/${key}`)).not.toBeNull());
    expect(window.location.pathname).toBe(`/admin/settings/${page.key}`);
    await waitFor(() =>
      expect(row(`${name}/${key}`)).toContainElement(document.activeElement as HTMLElement),
    );
  });

  it('leads back to Add server from each page where it was opened from there', async () => {
    const view = await open('/admin/settings/servers?from=add-server#compute-setting-ssh-key');
    const back = () => screen.queryAllByRole('link', { name: 'Back to Add server' });
    // One for a phone, where the heading of the settings is not shown.
    expect(back()).toHaveLength(2);
    fireEvent.click(within(rail()).getByRole('link', { name: 'Security' }));
    expect(at()).toBe('/admin/settings/security');
    expect(window.location.search).toBe('?from=add-server');
    expect(back()[0]).toHaveAttribute('href', '/admin/servers/add');
    fireEvent.click(within(rail()).getByRole('link', { name: 'All settings' }));
    expect(back()).toHaveLength(1);
    view.unmount();
    await open('/admin/settings/servers');
    expect(back()).toHaveLength(0);
  });

  it('says that nothing could be read from a control plane without the settings', async () => {
    const actual: typeof api = await vi.importActual('@/lib/api/adminConfiguration');
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ settings: [] }), { status: 200 })),
    );
    read.mockImplementation(() => actual.getConfiguration());
    window.history.replaceState(null, '', '/admin/settings/tasks');
    render(<SettingsPages />);
    expect(await screen.findByText(/The control plane sent no settings/)).toBeVisible();
    expect(heading(/^Tasks/)).toBeVisible();
    vi.unstubAllGlobals();
  });

  it('answers an address of no subject', async () => {
    await open('/admin/settings/nothing');
    expect(screen.getByText(/There are no settings at this address/)).toBeVisible();
  });
});

describe('an address with a setting and not its subject', () => {
  const list = () => screen.queryByRole('list', { name: 'Subjects' });

  it('opens at the setting without the list of all subjects before it', async () => {
    let answer = () => {};
    const server = settingsServer();
    await open('/admin/settings#alert_webhook_url', server);
    expect(list()).toBeNull();
    cleanup();
    appQueryClient.clear();
    read.mockImplementation(
      () => new Promise((resolve) => (answer = () => resolve(server.read()))),
    );
    window.history.replaceState(null, '', '/admin/settings#alert_webhook_url');
    render(<SettingsPages />);
    expect(screen.getByText('Loading settings…')).toBeInTheDocument();
    expect(list()).toBeNull();
    await act(async () => answer());
    expect(heading(/^Alerts and logs/)).toBeVisible();
    expect(at()).toBe('/admin/settings/alerts#alert_webhook_url');
    expect(list()).toBeNull();
    // The way back is to the list.
    fireEvent.click(screen.getByRole('link', { name: 'All settings' }));
    expect(list()).toBeVisible();
  });

  it('shows all subjects where no setting has that name, or none can be read', async () => {
    await open('/admin/settings#gone');
    expect(list()).toBeVisible();
    cleanup();
    appQueryClient.clear();
    read.mockRejectedValue(new Error('No answer'));
    window.history.replaceState(null, '', '/admin/settings#alert_webhook_url');
    render(<SettingsPages />);
    expect(await screen.findByText(/Could not read the settings: No answer/)).toBeVisible();
    expect(list()).toBeVisible();
  });
});

describe('a stored value that cannot be used', () => {
  const secret = { document: 'application', key: 'accounts.smtp_password' };

  it('is explained at its row, and may be replaced by the default in use', async () => {
    const server = settingsServer({ 'application/site.app_name': { problem: LONG_PROBLEM } });
    await open('/admin/settings/general', server);
    expect(control('site.app_name')).toHaveAccessibleDescription(
      expect.stringContaining(LONG_PROBLEM),
    );
    // Entering what is shown is a change: the stored value is something else.
    fireEvent.change(control('site.app_name'), { target: { value: 'Lab Agent' } });
    fireEvent.change(control('site.app_name'), { target: { value: 'Cloud Agent' } });
    saveIn(await openReview());
    await waitFor(() => expect(save).toHaveBeenCalled());
    expect(save.mock.calls[0][0].documents[0].changes).toHaveProperty(['site.app_name']);
    await waitFor(() => expect(screen.queryByText(LONG_PROBLEM)).toBeNull());
  });

  it('is explained at a secret, which counts as set', async () => {
    const id = `${secret.document}/${secret.key}`;
    await open(
      '/admin/settings/messages',
      settingsServer({
        'application/accounts.smtp_host': { value: 'smtp.example.org' },
        [id]: { configured: true, problem: LONG_PROBLEM },
      }),
    );
    const line = within(row(id)!);
    expect(line.getByText(LONG_PROBLEM)).toBeVisible();
    fireEvent.click(line.getByRole('button', { name: /^Replace/ }));
    fireEvent.change(control(secret.key), { target: { value: 'new-secret' } });
    saveIn(await openReview());
    await waitFor(() => expect(save).toHaveBeenCalled());
    expect(save.mock.calls[0][0].documents[0].changes).toEqual({ [secret.key]: 'new-secret' });
  });

  it('outside the choices is shown, and replaced once the password is entered again', async () => {
    const id = 'accounts.smtp_security';
    const server = settingsServer({
      'application/accounts.smtp_host': { value: 'smtp.example.org' },
      [`application/${id}`]: { value: 'startls', problem: 'Choose one of starttls, tls, none.' },
      'application/accounts.smtp_password': { configured: true },
    });
    await open('/admin/settings/messages', server);
    const security = screen.getByRole('combobox', { name: /^SMTP security/ });
    expect(security).toHaveTextContent(/^startls$/);
    expect(optionNames(security)).toEqual(['STARTTLS', 'TLS', 'None', 'startls']);
    chooseOption(security, 'STARTTLS');
    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Review' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    const password = within(row('application/accounts.smtp_password')!);
    expect(password.getByText(/^Enter SMTP password again, or remove it, to change/)).toBeVisible();
    fireEvent.click(password.getByRole('button', { name: /^Replace/ }));
    fireEvent.change(control('accounts.smtp_password'), { target: { value: 'entered-again' } });
    const dialog = await openReview();
    expect(dialog).toHaveTextContent('FromstartlstoSTARTTLS');
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(server.read().documents.application!.settings[id]).toEqual({ value: 'starttls' });
  });

  it('is not named again by what refuses it, at its row and in the review', async () => {
    const named = 'Invalid value for Contact (site.contact_url)';
    const why = 'Use an http:// or https:// address, or mailto: and one address.';
    const server = settingsServer({
      'application/site.docs_url': {
        problem: 'Invalid value for Documentation (site.docs_url). Use https.; using the default',
      },
    });
    await open('/admin/settings/general', server);
    expect(row('application/site.docs_url')).toHaveTextContent('Invalid value. Use https.; using');
    const settings = [
      { document: 'application', key: 'site.contact_url', message: `${named}. ${why}` },
    ];
    save.mockRejectedValue(new APIError(api.SETTINGS_REFUSED, 'Refused.', 422, { settings }));
    fireEvent.change(control('site.contact_url'), { target: { value: 'ftp://example.org' } });
    const dialog = await openReview();
    saveIn(dialog);
    expect(await within(dialog).findByText(`Invalid value. ${why}`)).toBeVisible();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(row('application/site.contact_url')).toHaveTextContent(`Invalid value. ${why}`);
    expect(row('application/site.contact_url')).not.toHaveTextContent('Invalid value for');
  });

  it('is brought on screen when it refuses the save of another setting', async () => {
    const server = settingsServer({
      'application/runtime_registry_url': { problem: LONG_PROBLEM },
    });
    await open('/admin/settings/general', server);
    const message = `${LONG_PROBLEM} Enter it again, or clear it.`;
    save.mockRejectedValue(
      new APIError(api.SETTINGS_REFUSED, 'Not saved', 422, {
        settings: [{ document: 'application', key: 'runtime_registry_url', message }],
      }),
    );
    fireEvent.change(control('site.app_name'), { target: { value: 'Lab Agent' } });
    saveIn(await openReview());
    await waitFor(() => expect(row('application/runtime_registry_url')).not.toBeNull());
    const broken = within(row('application/runtime_registry_url')!);
    expect(broken.getByText(message)).toBeVisible();
    // Which says what is wrong too.
    expect(broken.queryByText(LONG_PROBLEM)).toBeNull();
    expect(screen.queryByRole('dialog')).toBeNull();
    // The change that was refused is still there.
    expect(within(rail()).getByRole('link', { name: /General.*1 not saved/ })).toBeVisible();
  });
});

it('takes a save that changed nothing for saved, without Undo', async () => {
  const server = settingsServer({ 'application/site.app_name': { value: 'Lab Agent' } });
  await open('/admin/settings/general', server);
  save.mockImplementation(async (change) => {
    server.save(change);
    return { documents: [{ document: 'application', host: null, revision: 1, changes: [] }] };
  });
  fireEvent.change(control('site.app_name'), { target: { value: 'Cloud Agent' } });
  saveIn(await openReview());
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(await screen.findByText('1 setting saved')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
});

it('takes a change back with the value the server recorded, and returns the focus', async () => {
  const server = settingsServer({ 'application/site.app_name': { value: 'Lab Agent' } });
  await open('/admin/settings/general', server);
  // The record says otherwise than this page.
  save.mockImplementationOnce(async (change) => {
    const answer = structuredClone(server.save(change));
    answer.documents[0].changes[0].previous = 'Recorded Agent';
    return answer;
  });
  fireEvent.change(control('site.app_name'), { target: { value: 'Team Agent' } });
  saveIn(await openReview());
  const undo = await screen.findByRole('button', { name: 'Undo' });
  undo.focus();
  fireEvent.click(undo);
  await waitFor(() => expect(control('site.app_name')).toHaveValue('Recorded Agent'));
  await waitFor(() => expect(control('site.app_name')).toHaveFocus());
});

/** The page reads again, as it does every half minute. */
const readAgain = async () => {
  const reads = read.mock.calls.length;
  fireEvent.click(screen.getAllByRole('button', { name: 'Refresh settings', hidden: true })[0]);
  await waitFor(() => expect(read.mock.calls.length).toBeGreaterThan(reads));
  await act(async () => {});
};
/** Ada Marsh saves `changes`, whatever is on this page. */
const saveElsewhere = (
  server: ReturnType<typeof settingsServer>,
  changes: Record<string, unknown>,
  document: 'application' | 'sandbox-archive' = 'application',
) => server.save({ documents: [{ document, reviewed_revision: 0, changes }] });
const enterSecret = (id: string, value: string) => {
  const line = within(row(id)!);
  const opened = line.queryByRole('button', { name: /^(Add|Replace)/ });
  if (opened) fireEvent.click(opened);
  fireEvent.change(line.getByLabelText(/./, { selector: 'input' }), { target: { value } });
};
const press = (dialog: HTMLElement, name: string | RegExp) =>
  fireEvent.click(within(dialog).getByRole('button', { name }));

describe('a secret that another administrator replaced', () => {
  const PASSWORD = 'accounts.smtp_password';
  const host = { 'application/accounts.smtp_host': { value: 'smtp.example.org' } };
  const theirs = { [PASSWORD]: 'theirs' };
  const enter = (value: string) => enterSecret(`application/${PASSWORD}`, value);

  it('is asked about after it was read again, and Keep mine replaces it', async () => {
    const server = settingsServer({ ...host, [`application/${PASSWORD}`]: { configured: true } });
    await open('/admin/settings/messages', server);
    enter('mine');
    saveElsewhere(server, theirs);
    await readAgain();
    // Made from the newer revision, and sent with it.
    fireEvent.change(control('accounts.smtp_from'), { target: { value: 'a@example.org' } });
    const dialog = await openReview();
    saveIn(dialog);
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Keep mine' }));
    expect(save.mock.calls[0][0].documents[0].reviewed).toEqual({
      'accounts.smtp_from': 2,
      [PASSWORD]: 1,
    });
    expect(server.savesOf('application')).toBe(1);
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(save.mock.calls[1][0].documents[0]).toMatchObject({
      reviewed: { [PASSWORD]: 2 },
      changes: { [PASSWORD]: 'mine' },
    });
  });

  it('is asked about where I go on typing after it was read again', async () => {
    const server = settingsServer(host);
    await open('/admin/settings/messages', server);
    enter('mine');
    saveElsewhere(server, theirs);
    await readAgain();
    enter('mine!');
    const dialog = await openReview();
    saveIn(dialog);
    expect(await within(dialog).findByText('Ada Marsh set this,', { exact: false })).toBeVisible();
    expect(server.savesOf('application')).toBe(1);
  });

  it('is asked about again where I go on typing after the question', async () => {
    const server = settingsServer(host);
    await open('/admin/settings/messages', server);
    enter('mine');
    saveElsewhere(server, theirs);
    let dialog = await openReview();
    saveIn(dialog);
    await within(dialog).findByRole('button', { name: 'Keep mine' });
    press(dialog, 'Cancel');
    enter('mine!');
    dialog = await openReview();
    expect(within(dialog).queryByRole('button', { name: 'Keep mine' })).toBeNull();
    saveIn(dialog);
    expect(await within(dialog).findByRole('button', { name: 'Keep mine' })).toBeVisible();
    expect(server.savesOf('application')).toBe(1);
  });

  it('is asked about after another question of the same document was answered', async () => {
    const server = settingsServer(host);
    await open('/admin/settings/messages', server);
    enter('mine');
    fireEvent.change(control('accounts.smtp_from'), { target: { value: 'mine@example.org' } });
    saveElsewhere(server, theirs);
    saveElsewhere(server, { 'accounts.smtp_from': 'theirs@example.org' });
    await readAgain();
    const dialog = await openReview();
    expect(dialog).toHaveTextContent('This was changed to theirs@example.org meanwhile.');
    press(dialog, 'Keep mine');
    saveIn(dialog);
    expect(await within(dialog).findByText('Ada Marsh set this,', { exact: false })).toBeVisible();
    // The other question is not asked again.
    expect(within(dialog).getAllByRole('button', { name: 'Keep mine' })).toHaveLength(1);
    expect(server.savesOf('application')).toBe(2);
    press(dialog, 'Keep mine');
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(server.savesOf('application')).toBe(3);
  });

  it('does not bring back a question about another setting that was answered', async () => {
    const server = settingsServer(host);
    await open('/admin/settings/messages', server);
    enter('mine');
    fireEvent.change(control('accounts.smtp_from'), { target: { value: 'mine@example.org' } });
    saveElsewhere(server, { 'accounts.smtp_from': 'theirs@example.org' });
    const dialog = await openReview();
    saveIn(dialog);
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Keep mine' }));
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(save).toHaveBeenCalledTimes(2);
    expect(save.mock.calls[1][0].documents[0].reviewed).toEqual({
      'accounts.smtp_from': 2,
      [PASSWORD]: 1,
    });
  });

  it('is not removed by Undo of the save that added one', async () => {
    const server = settingsServer(host);
    await open('/admin/settings/messages', server);
    enter('mine');
    saveIn(await openReview());
    const undo = await screen.findByRole('button', { name: 'Undo' });
    saveElsewhere(server, theirs);
    await readAgain();
    fireEvent.click(undo);
    expect(await screen.findByText(/^Not changed back.* changed again since\.$/)).toBeVisible();
    expect(server.read().documents.application!.settings[PASSWORD].configured).toBe(true);
  });
});

/** Every secret that is sent where other settings say, as the control plane publishes them. */
const SENT = SETTINGS_PAGES.flatMap((page) =>
  page.groups.flatMap(({ settings, when }) =>
    settings
      .filter(({ sent_to: places }) => places?.length)
      .map((secret) => ({ name: secret.label, page: page.key, when: when[0] ?? {}, secret })),
  ),
);
const definitionOf = (document: string, key: string) =>
  SETTINGS_PAGES.flatMap(({ groups }) => groups.flatMap(({ settings }) => settings)).find(
    (one) => one.document === document && one.key === key,
  )!;

describe('where a secret is sent', () => {
  it.each(SENT)(
    'is in the review of $name, and asked about where somebody changed it',
    async ({ page, when, secret }) => {
      const document = secret.document as 'application' | 'sandbox-archive';
      const id = `${document}/${secret.key}`;
      const states = Object.fromEntries(
        Object.entries(when).map(([key, value]) => [`${document}/${key}`, { value }]),
      );
      const server = settingsServer(states);
      await open(`/admin/settings/${page}`, server);
      enterSecret(id, 'mine'.repeat(10));
      const places = secret.sent_to!.map((key) => definitionOf(document, key));
      let dialog = await openReview();
      for (const { label } of places) {
        expect(within(dialog).getByText(/^Goes with/)).toHaveTextContent(label);
      }
      press(dialog, 'Cancel');

      for (const place of places) {
        const value =
          place.choices?.at(-1)?.value ?? (place.kind === 'integer' ? 2525 : 'new.example.net');
        const words = place.choices?.at(-1)?.label ?? String(value);
        const saves = server.savesOf(document);
        saveElsewhere(server, { [place.key]: value }, document);
        dialog = await openReview();
        saveIn(dialog);
        const question = await within(dialog).findByRole('group', { name: /meanwhile$/ });
        expect(question).toHaveTextContent(`${place.label} went from `);
        expect(question).toHaveTextContent(` to ${words}, changed by Ada Marsh,`);
        expect(question).toHaveTextContent(/Your new .* would be sent there\./);
        // Nobody did anything to the secret itself.
        expect(question).not.toHaveTextContent(/(set|removed) this/);
        expect(within(dialog).getByText(/^Goes with/)).toHaveTextContent(`${place.label} ${words}`);
        expect(server.savesOf(document)).toBe(saves + 1);
        press(dialog, 'Send it there');
        expect(within(dialog).queryByRole('group', { name: /meanwhile$/ })).toBeNull();
        press(dialog, 'Cancel');
      }
      dialog = await openReview();
      saveIn(dialog);
      await waitFor(() => expect(dialog).not.toBeInTheDocument());
      expect(server.read().documents[document]!.settings[secret.key].configured).toBe(true);
    },
  );

  const PASSWORD = 'accounts.smtp_password';
  const HOST = 'accounts.smtp_host';
  const smtp = {
    'application/accounts.email_provider': { value: 'smtp' },
    [`application/${HOST}`]: { value: 'smtp.example.org' },
  };

  it('is shown at its row with the question, and the secret can be discarded', async () => {
    const server = settingsServer(smtp);
    await open('/admin/settings/messages', server);
    enterSecret(`application/${PASSWORD}`, 'mine');
    saveElsewhere(server, { [HOST]: 'other.example.net' });
    const dialog = await openReview();
    saveIn(dialog);
    await within(dialog).findByText(
      /^SMTP host went from smtp\.example\.org to other\.example\.net/,
    );
    expect(control(HOST)).toHaveValue('other.example.net');
    press(dialog, 'Discard my SMTP password');
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(server.read().documents.application!.settings[PASSWORD].configured).toBe(false);
  });

  it('is asked about again where it was changed again, with the newest at once', async () => {
    const server = settingsServer(smtp);
    await open('/admin/settings/messages', server);
    enterSecret(`application/${PASSWORD}`, 'mine');
    saveElsewhere(server, { [HOST]: 'other.example.net', [PASSWORD]: 'theirs' });
    const dialog = await openReview();
    saveIn(dialog);
    const question = await within(dialog).findByRole('group', { name: /meanwhile$/ });
    expect(question).toHaveTextContent('Ada Marsh set this,');
    expect(question).toHaveTextContent(
      'SMTP host went from smtp.example.org to other.example.net, changed by Ada Marsh',
    );
    saveElsewhere(server, { [HOST]: 'third.example.net' });
    await readAgain();
    expect(question).toHaveTextContent('SMTP host is now third.example.net.');
    press(dialog, 'Send it there');
    saveIn(dialog);
    expect(
      await within(dialog).findByText(
        /^SMTP host went from other\.example\.net to third\.example\.net, changed by Ada/,
      ),
    ).toBeVisible();
    expect(server.savesOf('application')).toBe(2);
  });

  describe('and put back to where it was, with an older change in the same review', () => {
    const [OLD, NEW] = ['smtp.example.org', 'other.example.net'];
    const older = () =>
      fireEvent.change(control('accounts.smtp_from'), { target: { value: 'mine@example.org' } });

    it('asks about a password that was entered for the place in between', async () => {
      const server = settingsServer(smtp);
      await open('/admin/settings/messages', server);
      older();
      saveElsewhere(server, { [HOST]: NEW });
      await readAgain();
      enterSecret(`application/${PASSWORD}`, 'mine');
      saveElsewhere(server, { [HOST]: OLD });
      const dialog = await openReview();
      saveIn(dialog);
      expect(
        await within(dialog).findByText(
          /^SMTP host went from other\.example\.net to smtp\.example\.org/,
        ),
      ).toBeVisible();
      expect(server.savesOf('application')).toBe(2);
    });

    it('asks again after Send it there', async () => {
      const server = settingsServer(smtp);
      await open('/admin/settings/messages', server);
      older();
      enterSecret(`application/${PASSWORD}`, 'mine');
      saveElsewhere(server, { [HOST]: NEW });
      const dialog = await openReview();
      saveIn(dialog);
      fireEvent.click(await within(dialog).findByRole('button', { name: 'Send it there' }));
      saveElsewhere(server, { [HOST]: OLD });
      saveIn(dialog);
      expect(
        await within(dialog).findByText(
          /^SMTP host went from other\.example\.net to smtp\.example\.org/,
        ),
      ).toBeVisible();
      expect(server.savesOf('application')).toBe(2);
    });
  });

  it('is asked about also where my own destination was given up for theirs', async () => {
    const server = settingsServer(smtp);
    await open('/admin/settings/messages', server);
    enterSecret(`application/${PASSWORD}`, 'mine');
    fireEvent.change(control(HOST), { target: { value: 'mine.example.org' } });
    saveElsewhere(server, { [HOST]: 'other.example.net' });
    const dialog = await openReview();
    expect(within(dialog).getByText(/^Goes with/)).toHaveTextContent('SMTP host mine.example.org');
    saveIn(dialog);
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Keep Ada’s' }));
    await waitFor(() => expect(dialog).toHaveAccessibleName('Review 1 change'));
    expect(within(dialog).getByText(/^Goes with/)).toHaveTextContent('SMTP host other.example.net');
    saveIn(dialog);
    expect(await within(dialog).findByRole('button', { name: 'Send it there' })).toBeVisible();
    expect(server.savesOf('application')).toBe(1);
  });
});

describe('a value that another administrator changed', () => {
  const [FIRST, SECOND] = ['turns.max_running_per_user', 'turns.max_queued_per_user'];
  const enter = (key: string, value: string) =>
    fireEvent.change(control(key), { target: { value } });
  const valueOf = (server: ReturnType<typeof settingsServer>, key: string) =>
    server.read().documents.application!.settings[key].value;

  it('is asked about once where it was read again after an older draft', async () => {
    const server = settingsServer();
    await open('/admin/settings/tasks', server);
    enter(FIRST, '7');
    enter(SECOND, '8');
    saveElsewhere(server, { [SECOND]: 9 });
    fireEvent.click(screen.getAllByRole('button', { name: 'Refresh settings' })[0]);
    const dialog = await openReview();
    press(dialog, 'Keep mine');
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(valueOf(server, SECOND)).toBe(8);
  });

  it('is not asked about where I entered mine over it', async () => {
    const server = settingsServer();
    await open('/admin/settings/tasks', server);
    enter(FIRST, '7');
    saveElsewhere(server, { [SECOND]: 9 });
    await readAgain();
    enter(SECOND, '8');
    const dialog = await openReview();
    expect(dialog).toHaveTextContent('From9to8');
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect([valueOf(server, FIRST), valueOf(server, SECOND)]).toEqual([7, 8]);
  });

  it('keeps its question while another one is answered', async () => {
    const server = settingsServer();
    await open('/admin/settings/tasks', server);
    enter(FIRST, '7');
    enter(SECOND, '8');
    saveElsewhere(server, { [FIRST]: 5, [SECOND]: 9 });
    const dialog = await openReview();
    saveIn(dialog);
    const [first] = await within(dialog).findAllByRole('button', { name: 'Keep mine' });
    fireEvent.click(first);
    // To the question that is left, then to Save.
    const second = within(dialog).getByRole('button', { name: 'Keep mine' });
    expect(second).toHaveFocus();
    expect(within(dialog).getByRole('button', { name: 'Save' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    fireEvent.click(second);
    expect(within(dialog).getByRole('button', { name: 'Save' })).toHaveFocus();
    expect([valueOf(server, FIRST), valueOf(server, SECOND)]).toEqual([5, 9]);
  });

  it('is asked about with the one that is saved now, after a refresh or Keep theirs', async () => {
    const server = settingsServer();
    await open('/admin/settings/tasks', server);
    enter(FIRST, '7');
    enter(SECOND, '8');
    saveElsewhere(server, { [SECOND]: 9 });
    const dialog = await openReview();
    saveIn(dialog);
    const question = await within(dialog).findByRole('group', { name: /changed meanwhile$/ });
    expect(question).toHaveTextContent('Ada Marsh changed this to 9,');
    saveElsewhere(server, { [SECOND]: 10 });
    await readAgain();
    expect(question).toHaveTextContent('This was changed to 10 meanwhile.');
    // Not read here yet.
    saveElsewhere(server, { [SECOND]: 11 });
    press(dialog, 'Keep theirs');
    await waitFor(() => expect(question).toHaveTextContent('This was changed to 11 meanwhile.'));
    expect(dialog).toHaveAccessibleName('Review 2 changes');
    press(dialog, 'Keep theirs');
    await waitFor(() => expect(dialog).toHaveAccessibleName('Review 1 change'));
    expect(within(dialog).getByRole('button', { name: 'Save' })).toHaveFocus();
    expect(control(SECOND)).toHaveValue('11');
  });
});

describe('Undo', () => {
  it('leaves alone what somebody else had set to the same', async () => {
    const server = settingsServer();
    await open('/admin/settings/general', server);
    fireEvent.change(control('site.app_name'), { target: { value: 'Same' } });
    fireEvent.change(control('site.org_name'), { target: { value: 'Mine only' } });
    saveElsewhere(server, { 'site.app_name': 'Same' });
    saveIn(await openReview());
    expect(
      await screen.findByText('2 settings saved. Undo leaves out Service name.'),
    ).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await screen.findByText('Changed back');
    const { settings } = server.read().documents.application!;
    expect([settings['site.app_name'].value, settings['site.org_name'].value]).toEqual([
      'Same',
      '',
    ]);
  });
});

describe('Undo of a text that the record does not hold whole', () => {
  const TERMS = 'application/accounts.terms_text';
  const long = 'Terms of the lab. '.repeat(400);
  const stored = (server: ReturnType<typeof settingsServer>) =>
    server.read().documents.application!.settings['accounts.terms_text'].value;
  /** Another text is entered and saved, over `was`, which is saved and not on the page. */
  async function replace(was?: string) {
    const server = settingsServer({ [TERMS]: { value: long } });
    await open('/admin/settings/sign-in', server);
    fireEvent.change(control('accounts.terms_text'), { target: { value: 'Short.' } });
    fireEvent.change(control('accounts.signup_per_hour'), { target: { value: '7' } });
    const dialog = await openReview();
    if (was) {
      save.mockImplementationOnce(async (change) => {
        saveElsewhere(server, { 'accounts.terms_text': was });
        return server.save(change);
      });
    }
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    return server;
  }

  it('brings back the whole text that this page has', async () => {
    const server = await replace();
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
    expect(await screen.findByText('Changed back')).toBeVisible();
    expect(stored(server)).toBe(long);
  });

  it('leaves out one that this page does not have, and says so before', async () => {
    const server = await replace(`${long}And more.`);
    expect(await screen.findByText('2 settings saved. Undo leaves out Terms text.')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    expect(await screen.findByText('Changed back')).toBeVisible();
    expect(stored(server)).toBe('Short.');
  });
});

describe('what is left to set up', () => {
  const PRIVATE_KEY = { key: 'github_app_private_key', label: 'Private key' };
  const left = {
    required: true,
    bootstrap_missing: [],
    groups: [
      {
        key: 'github',
        label: 'GitHub account connections',
        required: false,
        configured: false,
        needs_setup: true,
        missing: [PRIVATE_KEY],
      },
    ],
  };
  const server = () => settingsServer({ 'application/github_app_id': { value: '7' } }, {}, left);

  it('is marked at its setting and at what waits for it', async () => {
    await open('/admin/settings/integrations', server());
    expect(row('application/github_app_private_key')).toHaveTextContent('Not set up');
    expect(screen.getByText('Missing: Private key')).toBeVisible();
  });

  it('is listed in administrator setup, with a way to each setting', async () => {
    const setup = <ConfigurationSetup recoveryToken="t" onDenied={vi.fn()} />;
    await open('/setup', server(), setup);
    fireEvent.click(screen.getByRole('link', { name: 'Private key' }));
    await waitFor(() => expect(control(PRIVATE_KEY.key)).toHaveFocus());
    expect(row(`application/${PRIVATE_KEY.key}`)).toHaveTextContent('Not set up');
  });

  it('is not known in administrator setup where a server from before does not tell', async () => {
    const before = server();
    const { setup: _setup, ...untold } = before.read();
    before.read = () => untold;
    const setup = <ConfigurationSetup recoveryToken="t" onDenied={vi.fn()} />;
    await open('/setup', before, setup);
    const notice = screen.getByRole('alert');
    expect(notice).toHaveTextContent(
      'Could not read what is left to set up: The server does not say it.',
    );
    before.read = server().read;
    fireEvent.click(within(notice).getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Administrator setup required')).toBeVisible();
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

it.each([
  ['the settings', <SettingsPages key="settings" />],
  // Nothing keeps the answers of a recovery token, so only the page itself can order them.
  ['administrator setup', <ConfigurationSetup key="setup" recoveryToken="t" onDenied={vi.fn()} />],
])('%s keep what was saved where an older read answers after it', async (_name, page) => {
  const server = settingsServer();
  await open('/admin/settings/general', server, page);
  const older = server.read();
  let answer = () => {};
  read.mockImplementationOnce(() => new Promise((resolve) => (answer = () => resolve(older))));
  fireEvent.click(screen.getAllByRole('button', { name: 'Refresh settings' })[0]);
  fireEvent.change(control('site.app_name'), { target: { value: 'Lab Agent' } });
  saveIn(await openReview());
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  await act(async () => answer());
  expect(control('site.app_name')).toHaveValue('Lab Agent');
});

it('brings an address of the former pages to its row', async () => {
  for (const [name, key] of [
    ['host-setting-agent_timeout_s', 'agent_timeout_s'],
    ['archive-setting-region', 'region'],
    ['archive-setting-s3_uri', 'bucket'],
  ]) {
    const view = await open(
      `/admin/settings#${name}`,
      settingsServer({ 'sandbox-archive/enabled': { value: true } }),
    );
    await waitFor(() => expect(control(key)).toHaveFocus());
    view.unmount();
    appQueryClient.clear();
  }
});

it.each(['terminal_idle_ttl_s', 'terminal_hard_ttl_s'])(
  'says that a lower %s closes open terminals',
  async (key) => {
    const server = settingsServer({ [`servers/${key}`]: { value: 7200 } });
    await open(`/admin/settings/sandboxes#host-setting-${key}`, server);
    await waitFor(() => expect(control(key)).not.toBeNull());
    fireEvent.change(control(key), { target: { value: '1' } });
    expect(await openReview()).toHaveTextContent(/Open terminals that .* are closed\./);
  },
);

it('creates a missing key here, and saves it once', async () => {
  await open('/admin/settings/security');
  const id = 'control_signing_secret';
  const line = within(row(`application/${id}`)!);
  fireEvent.click(line.getByRole('button', { name: /^Create/ }));
  saveIn(await openReview());
  await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
  expect(save.mock.calls[0][0].documents[0].changes[id]).toMatch(/^[0-9a-f]{64}$/);
});

describe('a save that the server made and cannot load', () => {
  const warning = 'The changes are saved, but settings secrets cannot be loaded.';
  const PASSWORD = 'accounts.smtp_password';

  it('closes the review, shows what is saved now, and says what is wrong', async () => {
    const server = settingsServer({ [`application/${PASSWORD}`]: { configured: true } });
    await open('/admin/settings/messages', server);
    enterSecret(`application/${PASSWORD}`, 'mine');
    fireEvent.change(control('accounts.smtp_from'), { target: { value: 'us@example.org' } });
    save.mockImplementation(async (change) => {
      server.save(change);
      throw new APIError(api.SAVED_NOT_LOADED, warning, 503);
    });
    const dialog = await openReview();
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(await screen.findByText(warning)).toBeVisible();
    // Undo would be a save as well.
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
    expect(control('accounts.smtp_from')).toHaveValue('us@example.org');
    expect(within(rail()).queryByText(/not saved/)).toBeNull();
    expect(save).toHaveBeenCalledOnce();
  });
});

describe('a test alert', () => {
  const send = vi.mocked(api.sendTestAlert);
  const press = async () => {
    await open('/admin/settings/alerts');
    fireEvent.click(screen.getByRole('button', { name: 'Send a test alert' }));
  };
  const waiting = /This can take up to 30 seconds/;

  it('says how long it may take, then that it was sent', async () => {
    let answer = (_: Awaited<ReturnType<typeof api.sendTestAlert>>) => {};
    send.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    await press();
    expect(await screen.findByText(waiting)).toBeVisible();
    const button = screen.getByRole('button', { name: 'Send a test alert' });
    expect(button).toHaveAttribute('aria-busy', 'true');
    fireEvent.click(button);
    expect(send).toHaveBeenCalledOnce();
    await act(async () => answer({ delivered: true, message: 'Delivered.', status: 200 }));
    expect(await screen.findByText('Test alert sent')).toBeVisible();
    expect(screen.queryByText(waiting)).toBeNull();
  });

  it.each([
    [
      'was not delivered',
      () => Promise.resolve({ delivered: false, message: 'No address.', status: null }),
      'No address.',
    ],
    [
      'has no webhook to go to',
      () =>
        Promise.reject(new APIError('alert_webhook_missing', 'Save an alert webhook first.', 409)),
      'Save an alert webhook first.',
    ],
    [
      'comes after too many',
      () => Promise.reject(new APIError('rate_limited', 'Too many test alerts were sent.', 429)),
      'Too many test alerts were sent.',
    ],
  ])('says under the heading that it %s', async (_what, answer, said) => {
    send.mockImplementation(answer);
    await press();
    expect(await screen.findByRole('alert')).toHaveTextContent(said);
    await waitFor(() => expect(screen.queryByText(waiting)).toBeNull());
    expect(screen.getByRole('button', { name: 'Send a test alert' })).not.toHaveAttribute(
      'aria-busy',
      'true',
    );
  });
});

it('names the servers that do not use the values yet', async () => {
  const using = { online: 5, using: 4, not_yet: ['runner-a'] };
  await open(
    '/admin/settings/sandboxes',
    settingsServer({}, { 'sandbox-archive': { servers: using } }),
  );
  expect(screen.getByText(/4 of 5 servers use these values/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'About Archives' }));
  expect(await screen.findByText('In use on 4 of 5 servers, not yet runner-a.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'About Size' }));
  const servers = await screen.findByRole('dialog', { name: 'About Size' });
  expect(within(servers).getByRole('link', { name: 'Servers' })).toHaveAttribute(
    'href',
    '/admin/servers',
  );
});

it('says at a setting which servers do not use its value yet, and what others have', async () => {
  const own = { 'runner-b': 600, 'runner-c': 7200 };
  const servers = { online: 4, using: 1, not_yet: ['runner-a'], own };
  await open(
    '/admin/settings/sandboxes',
    settingsServer({ 'servers/agent_timeout_s': { servers } }),
  );
  fireEvent.click(within(row('servers/agent_timeout_s')!).getByRole('button', { name: /^About/ }));
  expect(await screen.findByText('1 of 2 servers, not yet runner-a')).toBeVisible();
  expect(screen.getByText('runner-b: 10 minutes, runner-c: 2 hours')).toBeVisible();
});
