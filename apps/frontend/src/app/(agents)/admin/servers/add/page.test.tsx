// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import toast from 'react-hot-toast';

import * as settings from '@/lib/api/adminConfiguration';
import * as api from '@/lib/api/compute';
import type { ComputeCatalog, ComputeConnection, ComputeProvider } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { chooseOption } from '@/components/ui/__tests__/select';
import { connectionFields, operationFields, passingCheck, providerFields } from '@/test/compute';
import { held } from '@/test/heldRequest';
import { configurationOf } from '@/test/settings';
import { serverDrafts } from '@/lib/serverDrafts';

import { emptyAdminAnswers } from '../../adminKept';
import { ADMIN_READ_LIMIT_MS } from '../../adminReads';
import ServerSetupPage from '../../settings/servers/setup/page';
import { createEncryptionKey } from './createEncryptionKey';
import AddServerPage from './page';
import { NEW_DRAFT } from './serverDraft';

const push = vi.hoisted(() => vi.fn());
const signedIn = vi.hoisted(() => ({ id: 'ada' }));
vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => signedIn.id,
}));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
  useSearchParams: () => new URLSearchParams(window.location.search),
}));
// Tells of a press that goes to the page, as the link does inside the app.
vi.mock('next/link', () => ({
  default: ({
    prefetch: _prefetch,
    onNavigate,
    ...props
  }: ComponentProps<'a'> & { prefetch?: boolean | null; onNavigate?: () => void }) => (
    <a
      {...props}
      onClick={(event) => {
        event.preventDefault();
        if (!event.ctrlKey) onNavigate?.();
      }}
    />
  ),
}));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn() } }));
vi.mock('@/lib/api/admin', async (original) => ({
  ...(await original<typeof import('@/lib/api/admin')>()),
  listAdminAuditLog: vi.fn(async () => ({ entries: [] })),
}));
vi.mock('@/lib/api/adminConfiguration', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminConfiguration')>()),
  getConfiguration: vi.fn(),
  saveConfiguration: vi.fn(),
}));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  checkComputeServer: vi.fn(),
  createAutomaticComputeSetup: vi.fn(),
  createComputeServer: vi.fn(),
  generateComputeSshKey: vi.fn(),
  getCloudLabAutoscaling: vi.fn(),
  getComputeAutomaticSetup: vi.fn(),
  getComputeConnections: vi.fn(),
  getComputeOperations: vi.fn(),
  getComputeProviders: vi.fn(),
  getComputeServers: vi.fn(),
  getComputeSetups: vi.fn(),
  saveComputeConnection: vi.fn(),
  validateComputeConnection: vi.fn(),
}));

const provider = { ...providerFields, capabilities: {}, fields: [], connection_fields: [] };
const providersWith = (project: string): ComputeProvider[] => [
  {
    ...provider,
    id: 'existing_ssh',
    label: 'Existing SSH server',
    modes: ['attach'],
    secret_label: 'SSH private key',
    connection_fields: [
      { key: 'known_hosts', label: 'Verified SSH host keys', type: 'textarea' as const },
    ],
  },
  {
    ...provider,
    id: 'cloudlab',
    label: 'CloudLab',
    modes: ['provision', 'attach'],
    requires_ssh_connection: true,
    capabilities: { import: true },
    secret_label: 'Portal API token',
    fields: [
      { key: 'project', label: 'Project', type: 'text' as const, setting: true, default: project },
    ],
  },
];
const connection = (id: string, provider_id: string): ComputeConnection => ({
  ...connectionFields,
  id,
  name: id,
  provider_id,
  configuration: {},
  status: 'verified',
  masked_summary: '',
  revision: 1,
  blocked_reasons: [],
});
const LINE = 'control.example ssh-ed25519 AAAAC3NzaC1lZDI1NTE5';
const hostKeys = (known: unknown) => {
  if (typeof known !== 'string' || !known.trim()) return [];
  const machine = { type: 'ssh-ed25519', fingerprint: 'SHA256:machine', marker: null };
  return known.split('\n').map((line) => ({ ...machine, hosts: [line.split(' ')[0]] }));
};
const key: ComputeConnection = {
  ...connection('servers', 'existing_ssh'),
  configuration: { known_hosts: LINE },
  host_keys: hostKeys(LINE),
};
const account = connection('lab', 'cloudlab');

/** The save that makes `id` the key which new servers accept. */
const choosing = (id: string) => ({
  documents: [{ document: 'compute', reviewed_revision: 0, changes: { ssh_connection_id: id } }],
});

/** What the control plane has, which each step of an administrator adds to. */
let has: {
  encryption: boolean;
  key: string | null;
  setup: boolean;
  project: string;
  saved: ComputeConnection[];
};
/** Saves one connection as the control plane keeps it. */
const keep = (kept: ComputeConnection) => {
  has.saved = [...has.saved.filter(({ id }) => id !== kept.id), kept];
  return { connection: kept };
};
const named = (id: string) => has.saved.find((item) => item.id === id)!;

const REVISION_7: settings.Configuration = {
  ...configurationOf(),
  documents: { application: { revision: 7, settings: {} } },
};

beforeEach(() => {
  vi.clearAllMocks();
  serverDrafts.clear();
  emptyAdminAnswers();
  signedIn.id = 'ada';
  sessionStorage.clear();
  has = {
    encryption: true,
    key: 'servers',
    setup: true,
    project: 'research',
    saved: [key, account],
  };
  vi.mocked(api.getComputeProviders).mockImplementation(
    async (): Promise<ComputeCatalog> => ({
      revision: 0,
      secret_store_configured: has.encryption,
      ssh_connection_id: has.key,
      deployment_profiles: has.setup ? [{ id: 'automatic-1', label: 'Prepared 1' }] : [],
      providers: providersWith(has.project),
    }),
  );
  vi.mocked(api.getComputeConnections).mockImplementation(async () => ({
    connections: has.saved,
  }));
  vi.mocked(api.validateComputeConnection).mockImplementation(async (id) =>
    keep({ ...named(id), status: 'verified', revision: named(id).revision + 1 }),
  );
  vi.mocked(api.saveComputeConnection).mockImplementation(async (body, id) => {
    const before = id ? named(id) : connection('lab', body.provider_id);
    return keep({
      ...before,
      name: body.name || before.name,
      configuration: { ...before.configuration, ...body.configuration },
      host_keys: hostKeys(body.configuration?.known_hosts),
      status: 'unverified',
      revision: before.revision + 1,
    });
  });
  vi.mocked(settings.saveConfiguration).mockImplementation(async ({ documents }) => {
    const [{ document, changes }] = documents;
    if (document === 'application') has.encryption = true;
    else has.key = String(changes.ssh_connection_id);
    return { documents: [] };
  });
  // Refuses what the real one does.
  vi.mocked(api.createAutomaticComputeSetup).mockImplementation(async ({ control }) => {
    const signIn = named(control.connection_id ?? '');
    if (!signIn.host_keys?.some(({ hosts }) => hosts.includes(control.address)))
      throw new Error('This SSH key has no verified host keys.');
    if (signIn.status !== 'verified') throw new Error('Validate the selected SSH connections.');
    has.setup = true;
    return { profiles: [{}, {}] } as never;
  });
  vi.mocked(api.createComputeServer).mockResolvedValue({ operation: operationFields as never });
  vi.mocked(api.getComputeOperations).mockResolvedValue({ operations: [] });
  vi.mocked(api.checkComputeServer).mockResolvedValue({ check: passingCheck() });
  vi.mocked(api.getComputeServers).mockResolvedValue({
    allocations: [],
    hosts: [],
    active_host: null,
    observed_at: '2026-12-20T00:00:00Z',
  });
  vi.mocked(api.getCloudLabAutoscaling).mockRejectedValue(new Error('off'));
  vi.mocked(api.getComputeSetups).mockResolvedValue({ setups: [] });
  vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
    revision: 0,
    available: true,
    deployment_sha: 'c'.repeat(40),
    blocked_reasons: [],
    defaults: {
      control: { connection_id: '', address: 'control.example', port: 22, username: 'operator' },
      chat_network_pool: '172.29.0.0/16',
      dns_server: '192.0.2.53',
      protected_cidrs: ['203.0.113.0/24'],
      slots: 2,
    },
  });
});
afterEach(cleanup);

const lines = () =>
  within(screen.getByRole('region', { name: 'Needed first' }))
    .getAllByRole('listitem')
    .map((line) => line.textContent);

const dialogNamed = (name: string) => within(screen.getByRole('dialog', { name }));
const create = () => screen.getByRole('button', { name: 'Create server' });
const settingsShown = () => screen.getByRole('region', { name: 'From settings' });
async function open() {
  const page = render(<AddServerPage />);
  await screen.findByRole('region', { name: 'Server' });
  return page;
}
const fill = () => {
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'willow' } });
  fireEvent.change(screen.getByLabelText('Folder for sandboxes'), {
    target: { value: '/mnt/data' },
  });
};
const created = () => vi.mocked(api.createComputeServer).mock.calls.map(([body]) => body);

describe('what a server needs first', () => {
  it('is not mentioned when all is there', async () => {
    render(<AddServerPage />);
    expect(await screen.findByRole('region', { name: 'Server' })).toBeVisible();
    expect(document.title).toMatch(/^Add server · Admin/);
    expect(screen.queryByText('Needed first')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create server' })).toBeEnabled();
    expect(api.getComputeAutomaticSetup).not.toHaveBeenCalled();
  });

  it('is made here one after another, and then the server can be created', async () => {
    has = { ...has, encryption: false, key: null, setup: false, saved: [] };
    vi.mocked(settings.getConfiguration).mockResolvedValue(REVISION_7);
    vi.mocked(api.generateComputeSshKey).mockImplementation(async () =>
      keep({
        ...key,
        configuration: { public_key: 'ssh-ed25519 AAAA servers' },
        host_keys: [],
        status: 'unverified',
      }),
    );
    render(<AddServerPage />);
    await screen.findByRole('region', { name: 'Needed first' });
    expect(lines()).toEqual([
      'Server credential keyCreate',
      'SSH key that new servers acceptAfter the server credential key',
      'Server setupAfter the keys',
      'CloudLab accountAfter the server credential key',
    ]);
    expect(screen.getByRole('button', { name: 'Create server' })).toBeDisabled();

    fireEvent.click(screen.getByRole('button', { name: 'Create' }));
    await screen.findByRole('button', { name: 'Add mine' });
    expect(settings.saveConfiguration).toHaveBeenCalledExactlyOnceWith({
      documents: [
        {
          document: 'application',
          reviewed_revision: 7,
          changes: { compute_encryption_key: expect.stringMatching(/^[0-9a-f]{64}$/) },
        },
      ],
    });

    fireEvent.click(screen.getByRole('button', { name: 'Create key' }));
    let dialog = await screen.findByRole('dialog', { name: 'Create an SSH key' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }));
    const prepare = await screen.findByRole('button', { name: 'Prepare' });
    expect(settings.saveConfiguration).toHaveBeenCalledTimes(2);
    expect(settings.saveConfiguration).toHaveBeenLastCalledWith(choosing('servers'));

    await waitFor(() => expect(prepare).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Prepare' }));
    dialog = await screen.findByRole('dialog', { name: 'Prepare servers' });
    // A key made here knows no machine yet, and the run would be refused with it.
    const run = within(dialog).getByRole('button', { name: 'Prepare' });
    expect(run).toHaveAttribute('aria-disabled', 'true');
    fireEvent.change(within(dialog).getByLabelText('Verified SSH host keys'), {
      target: { value: LINE },
    });
    fireEvent.click(run);
    await waitFor(() => expect(lines()).toEqual(['CloudLab accountAdd']));

    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    dialog = await screen.findByRole('dialog', { name: 'Add a cloud account' });
    fireEvent.change(within(dialog).getByLabelText('Portal API token'), {
      target: { value: 'token' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add and check' }));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Create server' })).toBeEnabled(),
    );
    expect(screen.queryByText('Needed first')).not.toBeInTheDocument();
    // The account that was just added is the one chosen.
    expect(screen.getByRole('combobox', { name: 'Account' })).toHaveTextContent('CloudLab account');
  });

  it('leaves the keys and the setup out for a server that is only listed', async () => {
    has = { ...has, key: null, setup: false, saved: [account] };
    render(<AddServerPage />);
    await screen.findByRole('region', { name: 'Needed first' });
    fireEvent.click(screen.getByRole('radio', { name: 'One I have' }));
    expect(lines()).toHaveLength(2);
    fireEvent.click(screen.getByText('More options'));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Only list it' }));
    expect(screen.queryByText('Needed first')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add to the list' })).toBeEnabled();
  });

  it('reads no setup, and waits for none, where only a server to list was typed', async () => {
    has = { ...has, setup: false };
    serverDrafts.set('ada', { ...NEW_DRAFT, mode: 'attach', observeOnly: true, moreOpen: true });
    const state = held<Awaited<ReturnType<typeof api.getComputeAutomaticSetup>>>();
    vi.mocked(api.getComputeAutomaticSetup).mockReturnValue(state.promise);
    render(<AddServerPage />);
    expect(await screen.findByRole('button', { name: 'Add to the list' })).toBeVisible();
    expect(api.getComputeAutomaticSetup).not.toHaveBeenCalled();
    // Any other server needs one, and the form stays while its state is read.
    fireEvent.click(screen.getByRole('checkbox', { name: 'Only list it' }));
    expect(lines()).toEqual([expect.stringContaining('Server setup')]);
    await waitFor(() => expect(api.getComputeAutomaticSetup).toHaveBeenCalledOnce());
    expect(screen.getByRole('checkbox', { name: 'Only list it' })).toBeVisible();
  });

  it('uses the one key that is there once it passes, and says why it is refused', async () => {
    has = { ...has, key: null };
    vi.mocked(api.validateComputeConnection).mockRejectedValueOnce(new Error('It cannot be read'));
    render(<AddServerPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Use servers' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('It cannot be read');
    expect(create()).toBeDisabled();
    expect(settings.saveConfiguration).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Use servers' }));
    await waitFor(() => expect(create()).toBeEnabled());
    expect(settings.saveConfiguration).toHaveBeenCalledExactlyOnceWith(choosing('servers'));
  });

  it('says that a run did not finish, also once the settings changed since', async () => {
    has = { ...has, setup: false };
    vi.mocked(api.createAutomaticComputeSetup).mockRejectedValueOnce(new Error('Timed out.'));
    const { unmount } = render(<AddServerPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Prepare' }));
    fireEvent.click(dialogNamed('Prepare servers').getByRole('button', { name: 'Prepare' }));
    await dialogNamed('Prepare servers').findByRole('alert');
    unmount();

    const status = await api.getComputeAutomaticSetup();
    const defaults = { ...status.defaults!, dns_server: '192.0.2.99' };
    vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({ ...status, defaults });
    render(<AddServerPage />);
    expect(await screen.findByText('Server setup, not finished')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Prepare' }));
    const dialog = dialogNamed('Prepare servers');
    fireEvent.click(dialog.getByRole('button', { name: 'Use that run’s values' }));
    expect(dialog.getByLabelText('DNS server')).toHaveValue('192.0.2.53');
  });

  it('leaves the key that somebody else chose meanwhile, and says which it is', async () => {
    has = { ...has, key: null, saved: [key, account] };
    vi.mocked(api.validateComputeConnection).mockImplementation(async (id) => {
      const answer = keep({ ...named(id), status: 'verified' });
      keep({ ...key, id: 'other', name: 'Other key' });
      has.key = 'other';
      return answer;
    });
    render(<AddServerPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Use servers' }));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        'servers works. New servers use Other key, which was chosen first.',
      ),
    );
    expect(settings.saveConfiguration).not.toHaveBeenCalled();
    await waitFor(() => expect(settingsShown()).toHaveTextContent('Other key'));
  });

  it('asks for the host keys with a key of one’s own', async () => {
    has = { ...has, key: null, saved: [account] };
    render(<AddServerPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Add mine' }));
    expect(
      dialogNamed('Add an SSH key').getByLabelText('Verified SSH host keys'),
    ).toBeInTheDocument();
  });

  it('leads to the choice when several keys are there, and back', async () => {
    has = { ...has, key: null, saved: [key, connection('other', 'existing_ssh'), account] };
    render(<AddServerPage />);
    expect(await screen.findByRole('link', { name: 'Choose a key' })).toHaveAttribute(
      'href',
      '/admin/settings/servers?from=add-server#ssh_connection_id',
    );
  });

  it('goes on once somebody else has made the encryption key', async () => {
    has = { ...has, encryption: false, key: null, saved: [] };
    vi.mocked(settings.getConfiguration).mockResolvedValue(REVISION_7);
    vi.mocked(settings.saveConfiguration).mockImplementation(async () => {
      has.encryption = true;
      throw new APIError('settings_refused', 'A key is there already.', 422);
    });
    render(<AddServerPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Create' }));
    expect(await screen.findByRole('button', { name: 'Create key' })).toBeEnabled();
    expect(lines()).toEqual([
      'SSH key that new servers acceptAdd mineCreate key',
      'CloudLab accountAdd',
    ]);
  });

  it('says why the encryption key could not be made, while it is not there', async () => {
    has = { ...has, encryption: false };
    vi.mocked(settings.getConfiguration).mockResolvedValue(REVISION_7);
    vi.mocked(settings.saveConfiguration).mockRejectedValue(new Error('It is not writable'));
    render(<AddServerPage />);
    const button = await screen.findByRole('button', { name: 'Create' });
    const reads = vi.mocked(api.getComputeProviders).mock.calls.length;
    fireEvent.click(button);
    expect(await screen.findByRole('alert')).toHaveTextContent('It is not writable');
    await waitFor(() =>
      expect(vi.mocked(api.getComputeProviders).mock.calls.length).toBeGreaterThan(reads),
    );
    expect(screen.getByRole('alert')).toHaveTextContent('It is not writable');
  });

  it('goes on with a Prepare that did not finish on the page of Server setup', async () => {
    has = { ...has, setup: false };
    vi.mocked(api.createAutomaticComputeSetup).mockRejectedValueOnce(new Error('Not answering'));
    const at = window.location.href;
    window.history.replaceState(null, '', '/admin/settings/servers/setup');
    const settingsPage = render(<ServerSetupPage />);
    const prepare = await screen.findByRole('button', { name: 'Prepare' });
    await waitFor(() => expect(prepare).toBeEnabled());
    fireEvent.click(prepare);
    fireEvent.click(dialogNamed('Prepare servers').getByRole('button', { name: 'Prepare' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Not answering');
    settingsPage.unmount();

    window.history.replaceState(null, '', '/admin/servers/add');
    render(<AddServerPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Try again' }));
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(create()).toBeEnabled());
    const [first, second] = vi
      .mocked(api.createAutomaticComputeSetup)
      .mock.calls.map(([body]) => body.request_id);
    expect(second).toBe(first);
    window.history.replaceState(null, '', at);
  });

  it('says why servers cannot be prepared, and leads to their page', async () => {
    has = { ...has, setup: false };
    vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue({
      available: false,
      deployment_sha: null,
      blocked_reasons: [{ code: 'no_release', message: 'This service has no release.' }],
    } as never);
    render(<AddServerPage />);
    expect(await screen.findByRole('link', { name: 'Open' })).toHaveAttribute(
      'href',
      '/admin/settings/servers/setup?from=add-server',
    );
    expect(screen.getByRole('alert')).toHaveTextContent('This service has no release.');
  });
});

it('opens Operations on the list of servers once the server is being created', async () => {
  render(<AddServerPage />);
  fireEvent.change(await screen.findByLabelText('Name'), { target: { value: 'willow' } });
  fireEvent.change(screen.getByLabelText('Folder for sandboxes'), {
    target: { value: '/mnt/data' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Create server' }));
  await waitFor(() => expect(push).toHaveBeenCalledExactlyOnceWith('/admin/servers?operations'));
  expect(vi.mocked(api.createComputeServer).mock.calls[0][0]).toMatchObject({
    name: 'willow',
    connection_id: 'lab',
  });
});

it('says why its reads failed, and reads again', async () => {
  vi.mocked(api.getComputeProviders).mockRejectedValueOnce(new Error('Not answering'));
  render(<AddServerPage />);
  expect(await screen.findByText(/Not answering/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('region', { name: 'Server' })).toBeVisible();
});

it('shows nothing to an account that is no longer an administrator', async () => {
  vi.mocked(api.getComputeConnections).mockRejectedValue(
    new APIError('FORBIDDEN', 'Forbidden', 403),
  );
  render(<AddServerPage />);
  await waitFor(() => expect(screen.queryByText('Add server')).not.toBeInTheDocument());
});

it('makes another encryption key each time, of 32 random bytes', async () => {
  vi.mocked(settings.getConfiguration).mockResolvedValue(REVISION_7);
  vi.mocked(settings.saveConfiguration).mockResolvedValue({} as never);
  await createEncryptionKey('ada');
  await createEncryptionKey('ada');
  const [one, two] = vi
    .mocked(settings.saveConfiguration)
    .mock.calls.map(([{ documents }]) => String(documents[0].changes.compute_encryption_key));
  for (const made of [one, two]) {
    expect(made).toMatch(/^[0-9a-f]{64}$/);
    // Random bytes repeat a few times at most.
    expect(new Set(made.match(/../g)).size).toBeGreaterThan(16);
  }
  expect(one).not.toBe(two);
});

describe('when another administrator changes the settings meanwhile', () => {
  const rowOf = (text: string) => within(settingsShown()).getByText(text).closest('dd')!;

  it('shows them on the beat of the Servers page and on coming back, marked as changed', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      await open();
      expect(rowOf('research')).not.toHaveTextContent('Changed');
      has.project = 'teaching';
      await act(() => vi.advanceTimersByTimeAsync(10_000));
      expect(rowOf('teaching')).toHaveTextContent('Changed');
      has.key = 'other';
      keep({ ...key, id: 'other', name: 'Other key' });
      fireEvent.focus(window);
      await waitFor(() => expect(rowOf('Other key')).toHaveTextContent('Changed'));
      expect(create()).toBeEnabled();
    } finally {
      vi.useRealTimers();
    }
  });

  it('sends nothing with others than were shown, and takes the next press', async () => {
    await open();
    fill();
    has.project = 'teaching';
    has.key = 'other';
    keep({ ...key, id: 'other', name: 'Other key' });
    fireEvent.click(create());
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Nothing was sent, because this has changed: Project, SSH key. Press Create server again to go on with what is shown now.',
    );
    expect(rowOf('teaching')).toHaveTextContent('Changed');
    expect(rowOf('Other key')).toHaveTextContent('Changed');
    expect(api.createComputeServer).not.toHaveBeenCalled();

    fireEvent.click(create());
    await waitFor(() => expect(created()).toHaveLength(1));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('sends nothing where the settings cannot be read, or lack something by now', async () => {
    await open();
    fill();
    vi.mocked(api.getComputeProviders).mockRejectedValueOnce(new Error('Not answering'));
    fireEvent.click(create());
    expect(await screen.findByRole('alert')).toHaveTextContent('Not answering');
    has.setup = false;
    fireEvent.click(create());
    expect(await screen.findByText(/something this server needs is no longer there/)).toBeVisible();
    expect(create()).toBeDisabled();
    expect(lines()).toEqual([expect.stringContaining('Server setup')]);
    expect(api.createComputeServer).not.toHaveBeenCalled();
  });

  it('asks again for an own server too, whose key may be another', async () => {
    await open();
    fireEvent.click(screen.getByRole('radio', { name: 'Own server' }));
    fill();
    has.key = 'other';
    keep({ ...key, id: 'other', name: 'Other key' });
    fireEvent.click(screen.getByRole('button', { name: 'Check and add' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('this has changed: SSH key. Press');
    expect(api.checkComputeServer).not.toHaveBeenCalled();
    expect(screen.getByRole('region', { name: 'Let the service sign in' })).toHaveTextContent(
      'Changed',
    );
  });

  it('asks once more after the check, during which the key may become another', async () => {
    await open();
    fireEvent.click(screen.getByRole('radio', { name: 'Own server' }));
    fill();
    vi.mocked(api.checkComputeServer).mockImplementationOnce(async () => {
      has.key = 'other';
      keep({ ...key, id: 'other', name: 'Other key' });
      return { check: passingCheck() };
    });
    const add = screen.getByRole('button', { name: 'Check and add' });
    fireEvent.click(add);
    expect(await screen.findByRole('alert')).toHaveTextContent('this has changed: SSH key. Press');
    expect(created()).toEqual([]);

    // The other key is checked on the machine before it is used there.
    fireEvent.click(add);
    await waitFor(() => expect(created()).toHaveLength(1));
    expect(api.checkComputeServer).toHaveBeenCalledTimes(2);
  });

  it('gives up a read that is not answered, and can be pressed again', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      await open();
      fill();
      vi.mocked(api.getComputeProviders).mockReturnValue(new Promise(() => {}));
      fireEvent.click(create());
      expect(await screen.findByRole('button', { name: 'Adding…' })).toBeVisible();
      await act(() => vi.advanceTimersByTimeAsync(ADMIN_READ_LIMIT_MS));
      expect(screen.getByRole('alert')).toHaveTextContent('Request timeout');
      expect(created()).toEqual([]);
      expect(create()).not.toHaveAttribute('aria-disabled', 'true');
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('what was typed', () => {
  const typed = () => [
    (screen.getByLabelText('Name') as HTMLInputElement).value,
    (screen.getByLabelText('Folder for sandboxes') as HTMLInputElement).value,
  ];

  it('is still there after leaving, with the kind of server, and leads back from the links', async () => {
    const page = await open();
    fireEvent.click(screen.getByRole('radio', { name: 'One I have' }));
    fill();
    expect(screen.getByRole('link', { name: 'Add another account' })).toHaveAttribute(
      'href',
      '/admin/settings/servers/cloud-accounts?add=cloudlab&from=add-server',
    );
    page.unmount();
    await open();
    expect(typed()).toEqual(['willow', '/mnt/data']);
    expect(screen.getByRole('radio', { name: 'One I have' })).toBeChecked();
  });

  it('is forgotten once the server is created', async () => {
    const page = await open();
    fill();
    fireEvent.click(create());
    await waitFor(() => expect(push).toHaveBeenCalled());
    page.unmount();
    await open();
    expect(typed()).toEqual(['', '/mydata']);
  });

  it('is forgotten on Cancel, and not on a Cancel that opens another tab', async () => {
    const page = await open();
    fill();
    const cancel = screen.getByRole('link', { name: 'Cancel' });
    fireEvent.click(cancel, { ctrlKey: true });
    page.unmount();
    const again = await open();
    expect(typed()[0]).toBe('willow');
    fireEvent.click(screen.getByRole('link', { name: 'Cancel' }));
    again.unmount();
    await open();
    expect(typed()[0]).toBe('');
  });

  it('finds the server of a request that was lost before leaving', async () => {
    vi.mocked(api.createComputeServer).mockRejectedValueOnce(new Error('No answer'));
    const page = await open();
    fill();
    fireEvent.click(create());
    expect(await screen.findByRole('alert')).toHaveTextContent('No answer');
    page.unmount();
    await open();
    fireEvent.click(create());
    await waitFor(() => expect(created()).toHaveLength(2));
    expect(created()[1].request_id).toBe(created()[0].request_id);
  });

  it('is shown to no other account, and is there again for its own', async () => {
    const page = await open();
    fill();
    page.unmount();
    signedIn.id = 'grace';
    const other = await open();
    expect(typed()).toEqual(['', '/mydata']);
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'rowan' } });
    other.unmount();
    signedIn.id = 'ada';
    await open();
    expect(typed()).toEqual(['willow', '/mnt/data']);
  });

  it('stays when an earlier server is created that was asked for before it', async () => {
    const answer = held<Awaited<ReturnType<typeof api.createComputeServer>>>();
    vi.mocked(api.createComputeServer).mockReturnValue(answer.promise);
    const page = await open();
    fill();
    fireEvent.click(create());
    await waitFor(() => expect(created()).toHaveLength(1));
    page.unmount();
    const again = await open();
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'rowan' } });
    await answer.answer({ operation: operationFields as never });
    again.unmount();
    await open();
    expect(typed()).toEqual(['rowan', '/mnt/data']);
  });
});

it('sends another request for another account', async () => {
  has.saved.push(connection('second', 'cloudlab'));
  vi.mocked(api.createComputeServer).mockRejectedValue(new Error('No answer'));
  await open();
  fill();
  const choice = screen.getByRole('combobox', { name: 'Account' });
  chooseOption(choice, 'lab');
  fireEvent.click(create());
  await screen.findByRole('alert');
  chooseOption(choice, 'second');
  fireEvent.click(create());
  await waitFor(() => expect(created()).toHaveLength(2));
  expect(created().map((body) => body.connection_id)).toEqual(['lab', 'second']);
  expect(created()[1].request_id).not.toBe(created()[0].request_id);
});

describe('an account that has not passed its check', () => {
  it('says why, can be checked again, and holds the server back until it passes', async () => {
    has.saved = [key];
    vi.mocked(api.validateComputeConnection).mockImplementationOnce(async (id) => {
      keep({ ...named(id), status: 'rejected' });
      throw new Error('The token has expired');
    });
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    fireEvent.change(dialogNamed('Add a cloud account').getByLabelText('Portal API token'), {
      target: { value: 'token' },
    });
    fireEvent.click(
      dialogNamed('Add a cloud account').getByRole('button', { name: 'Add and check' }),
    );
    expect(await screen.findByRole('alert')).toHaveTextContent('The token has expired');
    expect(create()).toBeDisabled();
    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: 'Account' })).toHaveTextContent('refused'),
    );
    expect(screen.getByRole('button', { name: 'Edit' })).toBeEnabled();

    fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
    await waitFor(() => expect(create()).toBeEnabled());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Edit' })).not.toBeInTheDocument();
  });

  it('is edited in place and checked again', async () => {
    has.saved = [key, { ...account, status: 'rejected' }];
    await open();
    expect(create()).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    const dialog = dialogNamed('Edit lab');
    fireEvent.change(dialog.getByLabelText('Portal API token'), { target: { value: 'newer' } });
    fireEvent.click(dialog.getByRole('button', { name: 'Save and check' }));
    await waitFor(() => expect(create()).toBeEnabled());
    expect(api.saveComputeConnection).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ expected_revision: 1 }),
      'lab',
    );
  });
});

const checkOwn = async () => {
  const page = await open();
  fireEvent.click(screen.getByRole('radio', { name: 'Own server' }));
  fill();
  fireEvent.click(screen.getByRole('button', { name: 'Check and add' }));
  return page;
};

describe('an own server that was not added', () => {
  const again = async (page: { unmount: () => void }) => {
    await screen.findByRole('alert');
    page.unmount();
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Check and add' }));
    await waitFor(() => expect(created()).toHaveLength(2));
  };

  it('is checked again after a refusal, also when the page was left', async () => {
    vi.mocked(api.createComputeServer).mockRejectedValueOnce(
      new APIError('invalid_compute_request', 'This name is taken', 409),
    );
    await again(await checkOwn());
    expect(api.checkComputeServer).toHaveBeenCalledTimes(2);
  });

  it.each([
    ['its answer was lost', new APIError('NETWORK_ERROR', 'No answer')],
    ['the service failed', new APIError('SERVER_ERROR', 'Internal error', 500)],
  ])('is not checked again where %s: it may be there', async (_, cause) => {
    vi.mocked(api.createComputeServer).mockRejectedValueOnce(cause);
    await again(await checkOwn());
    expect(api.checkComputeServer).toHaveBeenCalledTimes(1);
  });
});

describe('leaving while the machine is checked', () => {
  it('stops there: no server is added and Operations does not open', async () => {
    const answer = held<Awaited<ReturnType<typeof api.checkComputeServer>>>();
    vi.mocked(api.checkComputeServer).mockReturnValue(answer.promise);
    const page = await checkOwn();
    await screen.findByRole('button', { name: 'Checking…' });
    const [, signal] = vi.mocked(api.checkComputeServer).mock.calls[0];
    page.unmount();
    expect(signal?.aborted).toBe(true);
    await answer.answer({ check: passingCheck() });
    expect(api.createComputeServer).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
  });

  it.each(['before the check', 'after it'])(
    'adds nothing where the page is left during the read %s',
    async (when) => {
      const answer = held<ComputeCatalog>();
      const readHeld = () => vi.mocked(api.getComputeProviders).mockReturnValueOnce(answer.promise);
      const page = await open();
      const catalog = await api.getComputeProviders();
      fireEvent.click(screen.getByRole('radio', { name: 'Own server' }));
      fill();
      if (when === 'after it')
        vi.mocked(api.checkComputeServer).mockImplementationOnce(async () => {
          readHeld();
          return { check: passingCheck() };
        });
      else readHeld();
      const reads = vi.mocked(api.getComputeProviders).mock.calls.length;
      fireEvent.click(screen.getByRole('button', { name: 'Check and add' }));
      const more = when === 'after it' ? 2 : 1;
      await waitFor(() =>
        expect(vi.mocked(api.getComputeProviders).mock.calls).toHaveLength(reads + more),
      );
      page.unmount();
      await answer.answer(catalog);
      await act(async () => {});
      expect(api.checkComputeServer).toHaveBeenCalledTimes(more - 1);
      expect(created()).toEqual([]);
    },
  );

  it('adds nothing either after Cancel, while the list of servers opens', async () => {
    const answer = held<Awaited<ReturnType<typeof api.checkComputeServer>>>();
    vi.mocked(api.checkComputeServer).mockReturnValue(answer.promise);
    await checkOwn();
    await screen.findByRole('button', { name: 'Checking…' });
    fireEvent.click(screen.getByRole('link', { name: 'Cancel' }));
    await answer.answer({ check: passingCheck() });
    expect(api.createComputeServer).not.toHaveBeenCalled();
  });

  it('opens nothing for a server whose request was out already, and forgets its values', async () => {
    const answer = held<Awaited<ReturnType<typeof api.createComputeServer>>>();
    vi.mocked(api.createComputeServer).mockReturnValue(answer.promise);
    const page = await checkOwn();
    await waitFor(() => expect(created()).toHaveLength(1));
    page.unmount();
    await answer.answer({ operation: operationFields as never });
    expect(push).not.toHaveBeenCalled();
    await open();
    expect(screen.getByLabelText('Name')).toHaveValue('');
  });
});
