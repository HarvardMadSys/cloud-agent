// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { listAdminAuditLog, type AdminAuditLogEntry } from '@/lib/api/admin';
import * as api from '@/lib/api/compute';
import type {
  AutomaticComputeSetupStatus,
  ComputeCatalog,
  ComputeConnection,
  ComputeSetup,
} from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { connectionFields } from '@/test/compute';
import { expectWaiting, held, press } from '@/test/heldRequest';

import ServerSetupPage from './page';

const toast = vi.hoisted(() => ({ success: vi.fn() }));
vi.mock('react-hot-toast', () => ({ default: toast }));
vi.mock('@/lib/api/admin', async (original) => ({
  ...(await original<typeof import('@/lib/api/admin')>()),
  listAdminAuditLog: vi.fn(),
}));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  createAutomaticComputeSetup: vi.fn(),
  getComputeAutomaticSetup: vi.fn(),
  getComputeConnections: vi.fn(),
  getComputeProviders: vi.fn(),
  getComputeSetups: vi.fn(),
  removeComputeSetup: vi.fn(),
  validateComputeConnection: vi.fn(),
}));

const RELEASE = 'c'.repeat(40);

const sshKey = (id: string, name: string, over: Partial<ComputeConnection> = {}) => ({
  ...connectionFields,
  id,
  name,
  provider_id: 'existing_ssh',
  configuration: {},
  status: 'verified',
  masked_summary: '',
  revision: 1,
  blocked_reasons: [],
  ...over,
});
const keys = [sshKey('control-key', 'servers'), sshKey('other-key', 'Other key')];

const parameters = {
  control: {
    connection_id: 'control-key',
    address: 'control.example.org',
    port: 22,
    username: 'operator',
  },
  chat_network_pool: '172.29.0.0/16',
  dns_server: '1.1.1.1',
  protected_cidrs: ['203.0.113.0/24', '198.51.100.0/24', '192.0.2.0/24'],
  slots: 2,
};
const available: AutomaticComputeSetupStatus = {
  revision: 0,
  available: true,
  deployment_sha: RELEASE,
  blocked_reasons: [],
};

const setup = (id: string, over: Partial<ComputeSetup> = {}): ComputeSetup => ({
  id,
  label: `Setup ${id}`,
  revision: 3,
  automatic: true,
  ready: true,
  pending: false,
  created_at: '2026-12-20T00:00:00Z',
  deployment_sha: RELEASE,
  servers: [],
  autoscaling: false,
  removable: true,
  control_plane: null,
  ...over,
});

function answer({
  status = available,
  setups = [],
  connections = keys,
  key = 'control-key',
}: {
  status?: AutomaticComputeSetupStatus;
  setups?: ComputeSetup[];
  connections?: ComputeConnection[];
  key?: string | null;
} = {}) {
  vi.mocked(api.getComputeAutomaticSetup).mockResolvedValue(status);
  vi.mocked(api.getComputeSetups).mockResolvedValue({ setups });
  vi.mocked(api.getComputeConnections).mockResolvedValue({ connections });
  vi.mocked(api.getComputeProviders).mockResolvedValue({
    providers: [],
    deployment_profiles: [],
    revision: 0,
    secret_store_configured: true,
    ssh_connection_id: key,
  } satisfies ComputeCatalog);
}

const prepared = { profiles: ['a', 'b'].map((id) => ({ id, label: id })) };

beforeEach(() => {
  sessionStorage.clear();
  answer();
  vi.mocked(listAdminAuditLog).mockResolvedValue({ entries: [], next_cursor: null } as never);
  vi.mocked(api.createAutomaticComputeSetup).mockResolvedValue(prepared as never);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

async function open(button = 'Prepare') {
  render(<ServerSetupPage />);
  const prepare = await screen.findByRole('button', { name: button });
  await waitFor(() => expect(prepare).toBeEnabled());
  fireEvent.click(prepare);
  return screen.getByRole('dialog');
}

const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

function fill() {
  type('SSH address', 'control.example.org');
  type('SSH user', 'operator');
  type('Sandbox networks', '172.29.0.0/16');
  type('DNS server', '1.1.1.1');
  type('Blocked networks', '203.0.113.0/24, 198.51.100.0/24\n192.0.2.0/24');
}

const send = (name = 'Prepare') =>
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name }));
const sent = () => vi.mocked(api.createAutomaticComputeSetup).mock.calls.map(([body]) => body);

describe('Server setup', () => {
  it('says what is prepared, when and by whom, and what uses each setup', async () => {
    vi.mocked(listAdminAuditLog).mockResolvedValue({
      entries: [
        {
          created_at: '2026-12-20T10:00:00Z',
          actor_type: 'admin',
          actor_account_id: 'ada',
          actor_label: 'Ada',
        } as unknown as AdminAuditLogEntry,
      ],
      next_cursor: null,
    } as never);
    answer({
      status: { ...available, defaults: parameters },
      setups: [
        setup('one', { servers: [{ id: 'web-1', name: 'web-1' }], removable: false }),
        setup('two', { autoscaling: true, removable: false }),
        setup('three'),
        setup('four', { ready: false, pending: true, removable: false }),
      ],
    });
    render(<ServerSetupPage />);
    expect(await screen.findByText('Ready')).toBeVisible();
    expect(screen.getByText('4, 1 in use')).toBeVisible();
    expect(screen.getByText('operator@control.example.org')).toBeVisible();
    expect(screen.getByText(/, the same as this service/)).toBeVisible();
    expect(screen.getByText('Last prepared').parentElement).toHaveTextContent(/by Ada/);
    const row = (id: string) => screen.getByText(`Setup ${id}`).closest('tr')!;
    expect(within(row('one')).getByRole('link', { name: 'web-1' })).toHaveAttribute(
      'href',
      '/admin/servers/web-1',
    );
    expect(row('two')).toHaveTextContent('Auto-scaling');
    expect(row('three')).toHaveTextContent('Free');
    expect(row('four')).toHaveTextContent('Being prepared');
  });

  it('asks for what a run needs and sends it with the key that new servers accept', async () => {
    answer({
      status: {
        ...available,
        machine_defaults: { control: { address: 'service-node.example.org' } },
      },
    });
    const dialog = await open();
    expect(screen.getByLabelText('SSH address')).toHaveValue('service-node.example.org');
    expect(screen.getByLabelText('Servers prepared for')).toHaveValue(2);
    expect(dialog).toHaveTextContent('It signs in with the SSH key servers.');
    fill();
    send();
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('2 setups prepared'));
    expect(sent()).toEqual([{ ...parameters, request_id: expect.any(String) }]);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('starts from what the last run had, and says what servers in use keep', async () => {
    answer({ status: { ...available, defaults: parameters }, setups: [setup('one')] });
    const dialog = await open('Prepare again');
    expect(dialog).toHaveTextContent('Servers in use keep what they have.');
    expect(screen.getByLabelText('Blocked networks')).toHaveValue(
      parameters.protected_cidrs.join('\n'),
    );
    expect(api.createAutomaticComputeSetup).not.toHaveBeenCalled();
    send();
    await waitFor(() => expect(sent()).toHaveLength(1));
    expect(sent()[0]).toEqual({ ...parameters, request_id: expect.any(String) });
  });

  it('checks a key that is not checked yet before the run', async () => {
    answer({ connections: [sshKey('control-key', 'servers', { status: 'unverified' })] });
    vi.mocked(api.validateComputeConnection).mockResolvedValue({ connection: keys[0] });
    await open();
    fill();
    send();
    await waitFor(() => expect(sent()).toHaveLength(1));
    expect(api.validateComputeConnection).toHaveBeenCalledWith('control-key');
  });

  it('names each part that is missing with the way to it, and prepares nothing', async () => {
    answer({
      key: null,
      status: {
        revision: 0,
        available: false,
        deployment_sha: null,
        blocked_reasons: [
          { code: 'release_missing', message: 'Redeploy the control plane with a release bundle.' },
          { code: 'credential_unavailable', message: 'Compute secret storage is not configured.' },
        ],
      },
    });
    render(<ServerSetupPage />);
    const missing = await screen.findByRole('alert');
    expect(missing).toHaveTextContent('Redeploy the control plane with a release bundle.');
    expect(within(missing).getByRole('link', { name: 'Set the key' })).toHaveAttribute(
      'href',
      expect.stringContaining('#application-setting-compute_encryption_key'),
    );
    expect(within(missing).getByRole('link', { name: 'Create a key' })).toHaveAttribute(
      'href',
      '/admin/settings/servers/ssh-keys',
    );
    expect(screen.getByRole('button', { name: 'Prepare' })).toBeDisabled();
    expect(screen.getByRole('link', { name: 'Add by hand' })).toHaveAttribute(
      'href',
      '/admin/settings/servers/setup/new',
    );
  });

  it('sends the same request again after a failure, and another once a value changes', async () => {
    vi.mocked(api.createAutomaticComputeSetup).mockRejectedValue(
      new Error('Connection timed out.'),
    );
    await open();
    fill();
    send();
    expect(await screen.findByRole('alert')).toHaveTextContent('Connection timed out.');
    send('Try again');
    await waitFor(() => expect(sent()).toHaveLength(2));
    expect(sent()[1]).toEqual(sent()[0]);
    await screen.findByRole('alert');
    type('DNS server', '8.8.8.8');
    send('Try again');
    await waitFor(() => expect(sent()).toHaveLength(3));
    expect(sent()[2].request_id).not.toBe(sent()[0].request_id);
  });

  it('holds the dialog while the run is out', async () => {
    const run = held<never>();
    vi.mocked(api.createAutomaticComputeSetup).mockReturnValue(run.promise);
    const dialog = await open();
    fill();
    press(within(dialog).getByRole('button', { name: 'Prepare' }));
    const waiting = await within(dialog).findByRole('button', { name: 'Preparing…' });
    await waitFor(() => expect(sent()).toHaveLength(1));
    expectWaiting(waiting, api.createAutomaticComputeSetup);
    fireEvent.keyDown(dialog, { key: 'Escape' });
    expect(dialog).toBeInTheDocument();
    expect(screen.getByLabelText('SSH address')).toHaveAttribute('readonly');
    await run.refuse(new Error('The SSH account needs passwordless sudo.'));
    expect(within(dialog).getByRole('alert')).toHaveTextContent('passwordless sudo');
  });

  it('goes on with the run a browser lost before the control plane kept it', async () => {
    vi.mocked(api.createAutomaticComputeSetup).mockRejectedValueOnce(new Error('Timed out.'));
    await open();
    fill();
    send();
    await screen.findByRole('alert');
    cleanup();

    render(<ServerSetupPage />);
    expect(await screen.findByText('Not finished')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(screen.getByLabelText('SSH address')).toHaveValue('control.example.org');
    send('Try again');
    await waitFor(() => expect(sent()).toHaveLength(2));
    expect(sent()[1]).toEqual(sent()[0]);
    // Once it has finished there is nothing left to go on with.
    expect(await screen.findByRole('button', { name: 'Prepare' })).toBeVisible();
  });

  const unfinished = {
    ...available,
    defaults: parameters,
    pending_request_id: 'setup-pending',
  };

  it('goes on with the key a run began with, even after new servers got another', async () => {
    answer({ status: unfinished, key: 'other-key' });
    const dialog = await open('Try again');
    expect(dialog).toHaveTextContent('It signs in with the SSH key servers.');
    send('Try again');
    await waitFor(() => expect(sent()).toHaveLength(1));
    // Another key would make it another request, which reserves setups again.
    expect(sent()[0]).toEqual({ ...parameters, request_id: 'setup-pending' });
  });

  it('starts over as another request, with the key that new servers have now', async () => {
    answer({ status: unfinished, key: 'other-key' });
    const dialog = await open('Try again');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Start over' }));
    expect(dialog).toHaveTextContent('It signs in with the SSH key Other key.');
    send();
    await waitFor(() => expect(sent()).toHaveLength(1));
    expect(sent()[0].control.connection_id).toBe('other-key');
    expect(sent()[0].request_id).not.toBe('setup-pending');
  });

  it('warns when the key has no host key for the machine', async () => {
    const hostKey = (hosts: string[]) => ({
      hosts,
      type: 'ssh-ed25519',
      fingerprint: 'SHA256:machine',
      marker: null,
    });
    const withKeys = (over: Partial<ComputeConnection>) =>
      answer({ connections: [sshKey('control-key', 'servers', over)] });
    withKeys({ host_keys: [] });
    await open();
    type('SSH address', 'control.example.org');
    expect(screen.getByText(/^servers has no verified host keys\./)).toBeVisible();
    cleanup();

    withKeys({ host_keys: [], unreadable_host_keys: 2 });
    await open();
    type('SSH address', 'control.example.org');
    expect(
      screen.getByText(/^None of the verified host keys on servers can be read\./),
    ).toBeVisible();
    cleanup();

    withKeys({ host_keys: [hostKey(['[control.example.org]:2222'])] });
    await open();
    type('SSH address', 'control.example.org');
    // On port 22 an entry for port 2222 is not this machine's.
    expect(screen.getByText(/^None of the verified host keys on servers is for/)).toBeVisible();
    type('SSH port', '2222');
    expect(screen.queryByText(/verified host keys/)).not.toBeInTheDocument();
    // An address or port that the run refuses is left to it.
    type('SSH port', '');
    expect(screen.queryByText(/verified host keys/)).not.toBeInTheDocument();
  });

  it('removes a free setup and names what stays on the control plane server', async () => {
    answer({
      setups: [
        setup('one', { servers: [{ id: 'web-1', name: 'web-1' }], removable: false }),
        setup('two', {
          control_plane: { accounts: ['tunnel-two'], ssh_policy_files: ['/etc/ssh/two.conf'] },
        }),
      ],
    });
    vi.mocked(api.removeComputeSetup)
      .mockRejectedValueOnce(new APIError('setup_in_use', 'A server uses it now.', 409))
      .mockResolvedValueOnce({ control_plane: null });
    render(<ServerSetupPage />);
    await screen.findByText('Setup two');
    const remove = (id: string) => {
      fireEvent.click(screen.getByRole('button', { name: `Actions for Setup ${id}` }));
      fireEvent.click(screen.getByRole('menuitem', { name: 'Remove' }));
      return screen.getByRole('dialog');
    };
    let dialog = remove('one');
    expect(dialog).toHaveAccessibleName('Setup one is in use');
    expect(within(dialog).getByRole('link', { name: 'web-1' })).toBeVisible();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }));

    dialog = remove('two');
    expect(dialog).toHaveTextContent('tunnel-two');
    expect(dialog).toHaveTextContent('/etc/ssh/two.conf');
    const yes = within(dialog).getByRole('button', { name: 'Remove' });
    fireEvent.click(yes);
    expect(await within(dialog).findByText('A server uses it now.')).toBeVisible();
    fireEvent.click(yes);
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Setup two removed'));
    expect(api.removeComputeSetup).toHaveBeenLastCalledWith('two', 3);
  });
});
