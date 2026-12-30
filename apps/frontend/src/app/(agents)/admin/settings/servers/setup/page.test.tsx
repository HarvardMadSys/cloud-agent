// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { agentApiBase } from '@/config/env';
import { clearAdminDrafts } from '@/lib/adminDrafts';
import { listAdminAuditLog, type AdminAuditLogEntry } from '@/lib/api/admin';
import { CONFIGURATION_CHANGED, saveConfiguration } from '@/lib/api/adminConfiguration';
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

import { emptyAdminAnswers } from '../../../adminKept';
import { computeProviders } from '../../../reads/servers';
import ServerSetupPage from './page';

const toast = vi.hoisted(() => ({ success: vi.fn() }));
const signedIn = vi.hoisted(() => ({ id: 'grace' }));
vi.mock('react-hot-toast', () => ({ default: toast }));
vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => signedIn.id,
}));
vi.mock('@/lib/api/admin', async (original) => ({
  ...(await original<typeof import('@/lib/api/admin')>()),
  listAdminAuditLog: vi.fn(),
}));
vi.mock('@/lib/api/adminConfiguration', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminConfiguration')>()),
  getConfiguration: () => new Promise(() => {}),
  saveConfiguration: vi.fn(),
}));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  createAutomaticComputeSetup: vi.fn(),
  generateComputeSshKey: vi.fn(),
  getComputeAutomaticSetup: vi.fn(),
  getComputeConnections: vi.fn(),
  getComputeProviders: vi.fn(),
  getComputeSetups: vi.fn(),
  removeComputeSetup: vi.fn(),
  saveComputeConnection: vi.fn(),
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
/** What a run sends, made from the values of the first revision. */
const asked = { ...parameters, request_id: expect.any(String), reviewed_revision: 0 };
const available: AutomaticComputeSetupStatus = {
  revision: 0,
  compares_revision: true,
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

/** The save that makes `id` the key which new servers accept. */
const choosing = (id: string) => ({
  documents: [{ document: 'compute', reviewed_revision: 0, changes: { ssh_connection_id: id } }],
});

const prepared = { profiles: ['a', 'b'].map((id) => ({ id, label: id })) };

beforeEach(() => {
  sessionStorage.clear();
  signedIn.id = 'grace';
  emptyAdminAnswers();
  window.history.replaceState(null, '', '/admin/settings/servers/setup');
  answer();
  vi.mocked(listAdminAuditLog).mockResolvedValue({ entries: [], next_cursor: null } as never);
  vi.mocked(api.createAutomaticComputeSetup).mockResolvedValue(prepared as never);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

async function open() {
  render(<ServerSetupPage />);
  const prepare = await screen.findByRole('button', { name: 'Prepare' });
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
    expect(sent()).toEqual([asked]);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('starts the first run from the values that were saved in Settings', async () => {
    const { control, ...others } = parameters;
    const { address, port, username } = control;
    answer({
      status: {
        ...available,
        machine_defaults: { ...others, slots: 5, control: { address, port, username } },
      },
    });
    await open();
    send();
    await waitFor(() => expect(sent()).toHaveLength(1));
    expect(sent()[0]).toEqual({ ...asked, slots: 5 });
  });

  it('starts from what the last run had, and says what servers in use keep', async () => {
    answer({ status: { ...available, defaults: parameters }, setups: [setup('one')] });
    const dialog = await open();
    expect(dialog).toHaveTextContent('Servers in use keep what they have.');
    expect(screen.getByLabelText('Blocked networks')).toHaveValue(
      parameters.protected_cidrs.join('\n'),
    );
    expect(api.createAutomaticComputeSetup).not.toHaveBeenCalled();
    send();
    await waitFor(() => expect(sent()).toHaveLength(1));
    expect(sent()[0]).toEqual(asked);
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
      '/admin/settings#compute_encryption_key',
    );
    // Keys are saved already, so which of them is the administrator's to say.
    expect(within(missing).getByRole('link', { name: 'Choose a key' })).toHaveAttribute(
      'href',
      '/admin/settings/servers#ssh_connection_id',
    );
    expect(screen.getByRole('button', { name: 'Prepare' })).toBeDisabled();
    expect(screen.getByRole('link', { name: 'Add by hand' })).toHaveAttribute(
      'href',
      '/admin/settings/servers/setup/new',
    );
  });

  it('has both ways to a setup from the start, and prepares nothing before it is read', async () => {
    const reading = held<never>();
    vi.mocked(api.getComputeAutomaticSetup).mockReturnValue(reading.promise);
    render(<ServerSetupPage />);
    const link = screen.getByRole('link', { name: 'Add by hand' });
    expect(link).toHaveAttribute('href', '/admin/settings/servers/setup/new');
    const prepare = screen.getByRole('button', { name: 'Prepare' });
    expect(prepare).toBeDisabled();
    await reading.answer(available as never);
    await screen.findByText('No setups yet. A new server needs one.');
    expect(screen.getByRole('link', { name: 'Add by hand' })).toBe(link);
    expect(screen.getByRole('button', { name: 'Prepare' })).toBe(prepare);
    expect(prepare).toBeEnabled();
  });

  describe('without any key', () => {
    const made = sshKey('made', 'servers', { status: 'unverified', host_keys: [] });

    beforeEach(() => {
      answer({ key: null, connections: [] });
      vi.mocked(api.generateComputeSshKey).mockResolvedValue({ connection: made });
      vi.mocked(api.validateComputeConnection).mockResolvedValue({
        connection: { ...made, status: 'verified' },
      });
    });

    async function create() {
      render(<ServerSetupPage />);
      fireEvent.click(await screen.findByRole('button', { name: 'Create key' }));
      const dialog = screen.getByRole('dialog', { name: 'Create an SSH key' });
      fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }));
    }

    it('makes one here, which new servers accept once it is checked', async () => {
      vi.mocked(saveConfiguration).mockImplementation(async () => {
        answer({ key: 'made', connections: [{ ...made, status: 'verified' }] });
        return { documents: [] };
      });
      await create();
      await waitFor(() => expect(toast.success).toHaveBeenCalledWith('New servers use servers'));
      expect(saveConfiguration).toHaveBeenCalledExactlyOnceWith(choosing('made'));
      await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
      expect(screen.getByRole('button', { name: 'Prepare' })).toBeEnabled();
    });

    it('keeps the key that somebody else chose meanwhile, and says which it is', async () => {
      vi.mocked(api.validateComputeConnection).mockImplementation(async () => {
        answer({ key: 'ada', connections: [made, sshKey('ada', 'key of Ada')] });
        return { connection: { ...made, status: 'verified' } };
      });
      await create();
      await waitFor(() =>
        expect(toast.success).toHaveBeenCalledWith(
          'servers works. New servers use key of Ada, which was chosen first.',
        ),
      );
      expect(saveConfiguration).not.toHaveBeenCalled();
    });

    it('keeps a key that was chosen while this one was saved', async () => {
      const ada = sshKey('ada', 'key of Ada');
      vi.mocked(api.validateComputeConnection).mockImplementation(async () => {
        answer({ key: null, connections: [made, ada] });
        return { connection: { ...made, status: 'verified' } };
      });
      const settings = [
        { document: 'compute', key: 'ssh_connection_id', value: 'ada', revision: 1 },
      ];
      vi.mocked(saveConfiguration).mockRejectedValueOnce(
        new APIError(CONFIGURATION_CHANGED, 'Settings changed.', 409, { settings }),
      );
      await create();
      await waitFor(() =>
        expect(toast.success).toHaveBeenCalledWith(
          'servers works. New servers use key of Ada, which was chosen first.',
        ),
      );
      expect(screen.queryByText('Settings changed.')).not.toBeInTheDocument();
    });

    it('says why the settings did not take it', async () => {
      vi.mocked(saveConfiguration).mockRejectedValueOnce(
        new APIError('settings_refused', 'There is no such SSH key.', 422),
      );
      await create();
      expect(await screen.findByText('There is no such SSH key.')).toBeVisible();
      expect(toast.success).not.toHaveBeenCalled();
    });

    it('does not go by a read that began before that choice', async () => {
      const early = held<ComputeCatalog>();
      const before = await api.getComputeProviders();
      vi.mocked(api.validateComputeConnection).mockImplementation(async () => {
        vi.mocked(api.getComputeProviders).mockReturnValueOnce(early.promise);
        void computeProviders.read('grace');
        answer({ key: 'ada', connections: [made, sshKey('ada', 'key of Ada')] });
        return { connection: { ...made, status: 'verified' } };
      });
      await create();
      await waitFor(() => expect(api.validateComputeConnection).toHaveBeenCalled());
      await early.answer(before);
      await waitFor(() =>
        expect(toast.success).toHaveBeenCalledWith(expect.stringContaining('chosen first')),
      );
      expect(saveConfiguration).not.toHaveBeenCalled();
    });

    it('says why its check failed, and takes it once it passes', async () => {
      vi.mocked(api.validateComputeConnection).mockImplementation(async () => {
        answer({ key: null, connections: [made] });
        throw new Error('The key does not load.');
      });
      await create();
      expect(await screen.findByText('The key does not load.')).toBeVisible();
      expect(saveConfiguration).not.toHaveBeenCalled();

      // Another try, once the key was edited.
      vi.mocked(api.validateComputeConnection).mockResolvedValue({
        connection: { ...made, status: 'verified' },
      });
      fireEvent.click(await screen.findByRole('button', { name: 'Use servers' }));
      await waitFor(() =>
        expect(saveConfiguration).toHaveBeenCalledExactlyOnceWith(choosing('made')),
      );
    });
  });

  it('says that it could not be read, and reads again', async () => {
    vi.mocked(api.getComputeSetups).mockRejectedValueOnce(new Error('Not answering'));
    render(<ServerSetupPage />);
    expect(await screen.findByText('Not answering')).toBeVisible();
    // Grey bars would say that it is still on its way.
    expect(screen.queryByText('Last prepared')).not.toBeInTheDocument();
    expect(screen.queryByText('Prepared')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('No setups yet. A new server needs one.')).toBeVisible();
    expect(screen.getByText('Last prepared')).toBeVisible();
    expect(screen.queryByText('Not answering')).not.toBeInTheDocument();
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

    // Add server prepares too. What it began is found here, and the other way round.
    window.history.replaceState(null, '', '/admin/servers/add');
    render(<ServerSetupPage />);
    expect(await screen.findByText('Not finished')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Prepare' }));
    expect(screen.getByLabelText('SSH address')).toHaveValue('control.example.org');
    send('Try again');
    await waitFor(() => expect(sent()).toHaveLength(2));
    expect(sent()[1]).toEqual(sent()[0]);
    // Once it has finished there is nothing left to go on with.
    await waitFor(() => expect(screen.queryByText('Not finished')).not.toBeInTheDocument());
  });

  describe('once the settings changed since the run a browser lost', () => {
    const edited = { ...parameters, dns_server: '9.9.9.9' };

    async function lose() {
      answer({ status: { ...available, defaults: parameters } });
      vi.mocked(api.createAutomaticComputeSetup).mockRejectedValueOnce(new Error('Timed out.'));
      await open();
      type('DNS server', '1.1.1.1');
      send();
      await screen.findByRole('alert');
      cleanup();
    }

    it('starts from what is saved, and says so', async () => {
      await lose();
      answer({ status: { ...available, defaults: edited } });
      const dialog = await open();
      expect(screen.getByText('Not finished')).toBeInTheDocument();
      expect(screen.getByLabelText('DNS server')).toHaveValue('9.9.9.9');
      expect(dialog).toHaveTextContent('The settings changed since the last run');
      send();
      await waitFor(() => expect(sent()).toHaveLength(2));
      expect(sent()[1]).toMatchObject({ dns_server: '9.9.9.9' });
      expect(sent()[1].request_id).not.toBe(sent()[0].request_id);
    });

    it('starts from what is saved also before the first run that arrived', async () => {
      const { control, ...others } = parameters;
      const { address, port, username } = control;
      const savedWith = (dns: string) => ({
        ...available,
        machine_defaults: { ...others, dns_server: dns, control: { address, port, username } },
      });
      answer({ status: savedWith('8.8.8.8') });
      vi.mocked(api.createAutomaticComputeSetup).mockRejectedValueOnce(new Error('Timed out.'));
      await open();
      send();
      await screen.findByRole('alert');
      cleanup();

      answer({ status: savedWith('9.9.9.9') });
      const dialog = await open();
      expect(screen.getByLabelText('DNS server')).toHaveValue('9.9.9.9');
      expect(dialog).toHaveTextContent('The settings changed since the last run');
      cleanup();

      answer({ status: savedWith('8.8.8.8') });
      expect(await open()).toHaveTextContent('The last run did not finish.');
    });

    it('takes the values of the run where they are asked for, and goes on with it', async () => {
      await lose();
      answer({ status: { ...available, defaults: edited } });
      const dialog = await open();
      fireEvent.click(within(dialog).getByRole('button', { name: 'Use that run’s values' }));
      expect(screen.getByLabelText('DNS server')).toHaveValue('1.1.1.1');
      expect(dialog).not.toHaveTextContent('The settings changed');
      send('Try again');
      await waitFor(() => expect(sent()).toHaveLength(2));
      expect(sent()[1]).toEqual(sent()[0]);
    });

    it('can go on with the run also where new servers have no key', async () => {
      await lose();
      answer({ status: { ...available, defaults: edited }, key: null });
      const dialog = await open();
      expect(dialog).toHaveTextContent('New servers have no SSH key to accept yet.');
      const prepare = within(dialog).getByRole('button', { name: 'Prepare' });
      expect(prepare).toHaveAttribute('aria-disabled', 'true');
      fireEvent.click(within(dialog).getByRole('button', { name: 'Use that run’s values' }));
      expect(dialog).not.toHaveTextContent('New servers have no SSH key');
      send('Try again');
      await waitFor(() => expect(sent()).toHaveLength(2));
      expect(sent()[1]).toEqual(sent()[0]);
    });

    it('knows the run again after another one was tried', async () => {
      await lose();
      answer({ status: { ...available, defaults: edited } });
      await open();
      vi.mocked(api.createAutomaticComputeSetup).mockRejectedValueOnce(new Error('Timed out.'));
      send();
      await screen.findByRole('alert');
      type('DNS server', '1.1.1.1');
      send('Try again');
      await waitFor(() => expect(sent()).toHaveLength(3));
      expect(sent()[1].request_id).not.toBe(sent()[0].request_id);
      expect(sent()[2]).toEqual(sent()[0]);
    });

    it('keeps the values of the run until another one is sent', async () => {
      await lose();
      answer({ status: { ...available, defaults: edited } });
      const dialog = await open();
      fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
      cleanup();
      expect(await open()).toHaveTextContent('The settings changed since the last run');
    });

    it('sends its values as the same run where they are typed again', async () => {
      await lose();
      answer({ status: { ...available, defaults: edited } });
      await open();
      type('DNS server', '1.1.1.1');
      send();
      await waitFor(() => expect(sent()).toHaveLength(2));
      expect(sent()[1]).toEqual(sent()[0]);
    });

    it('forgets it once the control plane says that it finished', async () => {
      await lose();
      // The control plane sorts what was typed, so its values say nothing of the run.
      const finished = { ...available, defaults: edited, pending_request_id: null };
      answer({ status: { ...finished, finished_request_ids: ['other', sent()[0].request_id] } });
      const dialog = await open();
      expect(screen.queryByText('Not finished')).not.toBeInTheDocument();
      expect(dialog).not.toHaveTextContent('The settings changed');
      cleanup();
      // Its setups can be removed later, and then nothing says it any more.
      answer({ status: { ...finished, finished_request_ids: ['other'] } });
      expect(await open()).not.toHaveTextContent('The settings changed');
    });

    it('calls no run unfinished that lost only its answer', async () => {
      await lose();
      answer({
        status: {
          ...available,
          defaults: { ...parameters, dns_server: '1.1.1.1' },
          finished_request_ids: [sent()[0].request_id],
        },
      });
      expect(await open()).not.toHaveTextContent('did not finish');
      expect(screen.queryByText('Not finished')).not.toBeInTheDocument();
    });

    it('goes on with it where they are the saved ones again, or its own', async () => {
      await lose();
      for (const defaults of [parameters, { ...parameters, dns_server: '1.1.1.1' }]) {
        answer({ status: { ...available, defaults } });
        const dialog = await open();
        expect(dialog).toHaveTextContent('The last run did not finish.');
        expect(screen.getByLabelText('DNS server')).toHaveValue('1.1.1.1');
        cleanup();
      }
    });
  });

  it('goes on with a run that was lost before the first was saved, until a value changes', async () => {
    const { control, ...others } = parameters;
    const { address, port, username } = control;
    const values = { ...others, control: { address, port, username } };
    const status = { ...available, machine_defaults: { control: { address } } };
    answer({ status });
    vi.mocked(api.createAutomaticComputeSetup).mockRejectedValueOnce(new Error('Timed out.'));
    await open();
    fill();
    send();
    await screen.findByRole('alert');
    cleanup();

    // They were saved in Settings meanwhile, or the page that kept the run knew of none.
    answer({ status: { ...available, machine_defaults: values } });
    expect(await open()).toHaveTextContent('The last run did not finish.');
    cleanup();
    const [key] = Object.keys(sessionStorage);
    const kept = JSON.parse(sessionStorage.getItem(key) ?? '');
    sessionStorage.setItem(key, JSON.stringify({ ...kept, made_from: null }));
    answer({ status });
    expect(await open()).toHaveTextContent('The last run did not finish.');
    cleanup();

    answer({ status: { ...available, machine_defaults: { ...values, slots: 5 } } });
    expect(await open()).toHaveTextContent('The settings changed since the last run');
  });

  it('goes on with a run that a page of the release before kept', async () => {
    answer({ status: { ...available, defaults: parameters } });
    vi.mocked(api.createAutomaticComputeSetup).mockRejectedValueOnce(new Error('Timed out.'));
    await open();
    type('DNS server', '8.8.8.8');
    send();
    await screen.findByRole('alert');
    cleanup();
    const [key] = Object.keys(sessionStorage);
    const kept = JSON.parse(sessionStorage.getItem(key) ?? '');
    const { control, slots } = parameters;
    const former = [
      [control.connection_id, control.address, control.port, control.username],
      parameters.chat_network_pool,
      parameters.dns_server,
      parameters.protected_cidrs,
      slots,
    ];
    sessionStorage.setItem(key, JSON.stringify({ ...kept, made_from: JSON.stringify(former) }));
    expect(await open()).toHaveTextContent('The last run did not finish.');
    cleanup();
    answer({ status: { ...available, defaults: { ...parameters, slots: 5 } } });
    expect(await open()).toHaveTextContent('The settings changed since the last run');
  });

  it('names no revision to a control plane of the release before, which refuses it', async () => {
    const { compares_revision: _, ...before } = available;
    answer({ status: { ...before, defaults: parameters } });
    await open();
    send();
    await waitFor(() => expect(sent()).toHaveLength(1));
    expect(sent()[0]).not.toHaveProperty('reviewed_revision');
    cleanup();

    // The page was opened before the update, and the run is sent after it.
    await open();
    answer({ status: { ...available, revision: 0, defaults: parameters } });
    send();
    await waitFor(() => expect(sent()).toHaveLength(2));
    expect(sent()[1]).toMatchObject({ reviewed_revision: 0 });
  });

  it('leaves out a value that was cleared since the last run', async () => {
    const { dns_server: _, ...others } = parameters;
    const status = { ...available, defaults: { ...others, control: { port: 22 } } };
    answer({ status });
    await open();
    expect(screen.getByLabelText('DNS server')).toHaveValue('');
    expect(screen.getByLabelText('SSH address')).toHaveValue('');
    expect(screen.getByLabelText('Sandbox networks')).toHaveValue('172.29.0.0/16');
  });

  describe('when somebody else saves values while the dialog is open', () => {
    const changed = (key: string, value: string | number | null) => ({
      document: 'compute',
      key: `server_setup.${key}`,
      value,
      revision: 5,
      by: 'Ada Lovelace',
      at: new Date().toISOString(),
    });
    const refusal = (...settings: ReturnType<typeof changed>[]) =>
      new APIError('configuration_changed', 'Someone changed a setting you reviewed.', 409, {
        settings,
      });
    const refuse = (...settings: ReturnType<typeof changed>[]) =>
      vi.mocked(api.createAutomaticComputeSetup).mockRejectedValueOnce(refusal(...settings));
    const at = (label: string) =>
      screen.queryByRole('group', { name: `${label} was changed meanwhile` });
    const choose = (label: string, name: string) =>
      fireEvent.click(within(at(label) as HTMLElement).getByRole('button', { name }));

    beforeEach(() => answer({ status: { ...available, revision: 4, defaults: parameters } }));

    it('asks at each of them and keeps what was typed', async () => {
      refuse(
        changed('slots', 4),
        changed('protected_cidrs', '192.0.2.0/24, 198.51.100.0/24'),
        changed('dns_server', null),
      );
      const dialog = await open();
      type('DNS server', '8.8.8.8');
      type('Sandbox networks', '172.30.0.0/16');
      send();

      await waitFor(() => expect(at('Servers prepared for')).toBeVisible());
      expect(sent()[0]).toMatchObject({ reviewed_revision: 4, dns_server: '8.8.8.8' });
      expect(at('Servers prepared for')).toHaveTextContent('Ada Lovelace changed this to 4');
      expect(at('DNS server')).toHaveTextContent('changed this to not set');
      expect(within(dialog).getAllByRole('button', { name: 'Keep mine' })[0]).toHaveFocus();
      expect(at('Sandbox networks')).toBeNull();
      expect(screen.getByLabelText('DNS server')).toHaveValue('8.8.8.8');
      expect(screen.getByLabelText('Sandbox networks')).toHaveValue('172.30.0.0/16');
      expect(dialog).not.toHaveTextContent('did not finish');

      // Nothing is sent until each is answered.
      const prepare = within(dialog).getByRole('button', { name: 'Prepare' });
      expect(prepare).toHaveAttribute('aria-disabled', 'true');
      choose('DNS server', 'Keep mine');
      choose('Servers prepared for', 'Keep Ada’s');
      expect(screen.getByLabelText('Servers prepared for')).toHaveValue(4);
      choose('Blocked networks', 'Keep Ada’s');
      expect(prepare).toHaveFocus();
      expect(sent()).toHaveLength(1);

      send();
      await waitFor(() => expect(sent()).toHaveLength(2));
      expect(sent()[1]).toMatchObject({
        reviewed_revision: 5,
        dns_server: '8.8.8.8',
        chat_network_pool: '172.30.0.0/16',
        protected_cidrs: ['192.0.2.0/24', '198.51.100.0/24'],
        slots: 4,
      });
    });

    it('does not ask about what its own last run has saved', async () => {
      vi.mocked(api.createAutomaticComputeSetup).mockRejectedValue(new Error('Timed out.'));
      await open();
      type('DNS server', '8.8.8.8');
      send();
      await screen.findByRole('alert');
      const own = { ...parameters, dns_server: '8.8.8.8' };
      const saved = { ...available, revision: 5, defaults: own };
      answer({ status: { ...saved, pending_request_id: sent()[0].request_id } });
      type('DNS server', '9.9.9.9');
      send('Try again');
      await waitFor(() => expect(sent()).toHaveLength(2));
      expect(sent()[1]).toMatchObject({ reviewed_revision: 5, dns_server: '9.9.9.9' });

      // Those of another run are not its own, also where they are the same.
      answer({ status: { ...saved, revision: 6, pending_request_id: 'another' } });
      await screen.findByRole('alert');
      send('Try again');
      await waitFor(() => expect(sent()).toHaveLength(3));
      expect(sent()[2]).toMatchObject({ reviewed_revision: 5 });
    });

    it('knows what its own run saved also once somebody else has saved more', async () => {
      const own = { ...parameters, dns_server: '8.8.8.8' };
      vi.mocked(api.createAutomaticComputeSetup).mockImplementationOnce(async (run) => {
        const pending_request_id = run.request_id;
        answer({ status: { ...available, revision: 5, defaults: own, pending_request_id } });
        throw new Error('Timed out.');
      });
      await open();
      type('DNS server', '8.8.8.8');
      send();
      await screen.findByRole('alert');
      answer({ status: { ...available, revision: 6, defaults: { ...own, slots: 4 } } });
      type('DNS server', '9.9.9.9');
      send('Try again');
      await waitFor(() => expect(sent()).toHaveLength(2));
      expect(sent()[1]).toMatchObject({ reviewed_revision: 5 });
    });

    /** Refused, answered with what was typed, and closed or sent again. */
    async function refused() {
      refuse(changed('slots', 4));
      type('Servers prepared for', '3');
      send(within(screen.getByRole('dialog')).queryByText('Try again') ? 'Try again' : 'Prepare');
      await waitFor(() => expect(at('Servers prepared for')).toBeVisible());
      answer({
        status: { ...available, revision: 5, defaults: { ...parameters, slots: 4 } },
      });
    }

    it('leaves nothing of a run that was refused', async () => {
      await open();
      await refused();
      cleanup();
      emptyAdminAnswers();
      expect(await open()).not.toHaveTextContent('last run');
      expect(screen.queryByText('Not finished')).not.toBeInTheDocument();
      expect(sessionStorage).toHaveLength(0);
    });

    it('keeps the run before it that did not finish', async () => {
      vi.mocked(api.createAutomaticComputeSetup).mockRejectedValueOnce(new Error('Timed out.'));
      await open();
      type('DNS server', '8.8.8.8');
      send();
      await screen.findByRole('alert');
      const kept = { ...sessionStorage };
      await refused();
      expect(screen.getByRole('dialog')).toHaveTextContent('The last run did not finish.');
      expect({ ...sessionStorage }).toEqual(kept);

      // The control plane had it after all, and somebody else's value is back to what it had.
      const own = { ...parameters, dns_server: '8.8.8.8' };
      const pending = { defaults: own, pending_request_id: sent()[0].request_id };
      answer({ status: { ...available, revision: 7, ...pending } });
      choose('Servers prepared for', 'Keep mine');
      send('Try again');
      await waitFor(() => expect(sent()).toHaveLength(3));
      expect(sent()[2]).toMatchObject({ reviewed_revision: 7, slots: 3 });
    });

    it.each([
      ['keeps the run before it also once the page was left', false],
      ['leaves nothing for an account that has signed out meanwhile', true],
    ])('%s', async (_, signedOut) => {
      vi.mocked(api.createAutomaticComputeSetup).mockRejectedValueOnce(new Error('Timed out.'));
      await open();
      type('DNS server', '8.8.8.8');
      send();
      await screen.findByRole('alert');
      const kept = { ...sessionStorage };
      const answered = Promise.withResolvers<never>();
      vi.mocked(api.createAutomaticComputeSetup).mockReturnValueOnce(answered.promise);
      type('Servers prepared for', '3');
      send('Try again');
      await waitFor(() => expect(sent()).toHaveLength(2));
      cleanup();
      if (signedOut) clearAdminDrafts(signedIn.id);
      await act(async () => answered.reject(refusal(changed('slots', 4))));
      expect({ ...sessionStorage }).toEqual(signedOut ? {} : kept);
    });

    it('goes on with a run that began after the question was answered', async () => {
      await open();
      await refused();
      choose('Servers prepared for', 'Keep mine');
      vi.mocked(api.createAutomaticComputeSetup).mockRejectedValueOnce(new Error('Timed out.'));
      send();
      await screen.findByRole('alert');
      cleanup();
      // It was made from what the question showed, and that is still what is saved.
      expect(await open()).toHaveTextContent('The last run did not finish.');
      expect(screen.getByLabelText('Servers prepared for')).toHaveValue(3);
    });
  });

  it('shows nobody else what an administrator typed for a run that was lost', async () => {
    vi.mocked(api.createAutomaticComputeSetup).mockRejectedValueOnce(new Error('Timed out.'));
    await open();
    fill();
    send();
    await screen.findByRole('alert');
    cleanup();

    signedIn.id = 'ada';
    await open();
    expect(screen.getByText('Not prepared')).toBeVisible();
    expect(screen.getByLabelText('SSH address')).toHaveValue('');
    expect(screen.getByLabelText('SSH user')).toHaveValue('');
    cleanup();

    signedIn.id = 'grace';
    await open();
    expect(screen.getByLabelText('SSH user')).toHaveValue('operator');
  });

  it('drops a run that was kept without the account that typed it', async () => {
    sessionStorage.setItem(
      `cloud-agent:automatic-server-setup:${agentApiBase}`,
      JSON.stringify({ deployment_sha: RELEASE, request_id: 'lost', parameters }),
    );
    await open();
    expect(screen.getByLabelText('SSH address')).toHaveValue('');
    expect(sessionStorage).toHaveLength(0);
  });

  const unfinished = {
    ...available,
    defaults: parameters,
    pending_request_id: 'setup-pending',
  };

  it('goes on with the key a run began with, even after new servers got another', async () => {
    answer({ status: unfinished, key: 'other-key' });
    const dialog = await open();
    expect(dialog).toHaveTextContent('It signs in with the SSH key servers.');
    send('Try again');
    await waitFor(() => expect(sent()).toHaveLength(1));
    // Another key would make it another request, which reserves setups again.
    expect(sent()[0]).toEqual({ ...asked, request_id: 'setup-pending' });
  });

  it('starts over as another request, with the key that new servers have now', async () => {
    answer({ status: unfinished, key: 'other-key' });
    const dialog = await open();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Start over' }));
    expect(dialog).toHaveTextContent('It signs in with the SSH key Other key.');
    send();
    await waitFor(() => expect(sent()).toHaveLength(1));
    expect(sent()[0].control.connection_id).toBe('other-key');
    expect(sent()[0].request_id).not.toBe('setup-pending');
  });

  describe('with a key that knows no machine', () => {
    const LINE = 'control.example.org ssh-ed25519 AAAAC3NzaC1lZDI1NTE5';
    const hostKey = (hosts: string[]) => ({
      hosts,
      type: 'ssh-ed25519',
      fingerprint: 'SHA256:machine',
      marker: null,
    });
    /** What the control plane keeps of the key. */
    let kept: ComputeConnection;
    const keep = (over: Partial<ComputeConnection>) => {
      kept = { ...kept, ...over };
      answer({ connections: [kept] });
    };
    const field = () => screen.getByLabelText('Verified SSH host keys');
    const prepare = () =>
      within(screen.getByRole('dialog')).getByRole('button', { name: /^(Prepare|Try again)$/ });

    // A control plane that refuses what the real one does.
    beforeEach(() => {
      kept = sshKey('control-key', 'servers', { host_keys: [], revision: 7 });
      keep({});
      vi.mocked(api.saveComputeConnection).mockImplementation(async (body, id) => {
        const { known_hosts: known } = body.configuration as { known_hosts: string };
        if (id !== kept.id || body.expected_revision !== kept.revision)
          throw new APIError('stale_revision', 'This key changed meanwhile.', 409);
        keep({
          name: body.name,
          configuration: { known_hosts: known },
          status: 'unverified',
          revision: kept.revision + 1,
          host_keys: known.split('\n').map((line) => hostKey([line.split(' ')[0]])),
        });
        return { connection: kept };
      });
      vi.mocked(api.validateComputeConnection).mockImplementation(async () => {
        keep({ status: 'verified', revision: kept.revision + 1 });
        return { connection: kept };
      });
      vi.mocked(api.createAutomaticComputeSetup).mockImplementation(async ({ control }) => {
        if (kept.status !== 'verified') throw new Error('Validate the selected SSH connections.');
        if (!kept.host_keys?.some(({ hosts }) => hosts.includes(control.address)))
          throw new Error('This SSH key has no verified host keys.');
        return prepared as never;
      });
    });

    it('asks for its host keys, saves them to the key and then prepares', async () => {
      const dialog = await open();
      expect(within(dialog).getByText(/^servers has no verified host keys/)).toBeVisible();
      fill();
      expect(prepare()).toHaveAttribute('aria-disabled', 'true');
      send();
      expect(api.saveComputeConnection).not.toHaveBeenCalled();
      expect(sent()).toHaveLength(0);

      fireEvent.change(field(), { target: { value: LINE } });
      expect(prepare()).toHaveAttribute('aria-disabled', 'false');
      send();
      await waitFor(() => expect(toast.success).toHaveBeenCalledWith('2 setups prepared'));
      expect(api.saveComputeConnection).toHaveBeenCalledExactlyOnceWith(
        {
          name: 'servers',
          provider_id: 'existing_ssh',
          configuration: { known_hosts: LINE },
          expected_revision: 7,
        },
        'control-key',
      );
      expect(sent()).toHaveLength(1);
    });

    it('keeps and sends nothing once the page has gone while the key was checked', async () => {
      let release = () => {};
      const released = new Promise<void>((resolve) => (release = resolve));
      const check = vi.mocked(api.validateComputeConnection).getMockImplementation()!;
      vi.mocked(api.validateComputeConnection).mockImplementation(async (...asked) => {
        await released;
        return check(...asked);
      });
      await open();
      fill();
      fireEvent.change(field(), { target: { value: LINE } });
      send();
      await waitFor(() => expect(api.validateComputeConnection).toHaveBeenCalled());

      cleanup();
      await act(async () => release());
      await waitFor(() => expect(kept.status).toBe('verified'));
      await act(async () => {});
      expect(sent()).toHaveLength(0);
      expect(sessionStorage).toHaveLength(0);
    });

    it('prepares nothing while they are for another machine', async () => {
      await open();
      fill();
      fireEvent.change(field(), {
        target: { value: 'other.example.org ssh-ed25519 AAAAC3NzaC1lZDI1NTE5' },
      });
      send();
      expect(await screen.findByRole('alert')).toHaveTextContent(
        'None of the verified host keys on servers is for control.example.org.',
      );
      expect(sent()).toHaveLength(0);
      // What was saved is what the next save replaces.
      fireEvent.change(field(), { target: { value: LINE } });
      send();
      await waitFor(() => expect(sent()).toHaveLength(1));
      expect(vi.mocked(api.saveComputeConnection).mock.calls[1][0].expected_revision).toBe(8);
    });

    it('saves other ones over what its own save and check left', async () => {
      vi.mocked(api.createAutomaticComputeSetup).mockRejectedValueOnce(
        new Error('Host key verification failed.'),
      );
      await open();
      fill();
      fireEvent.change(field(), { target: { value: LINE } });
      send();
      expect(await screen.findByText('Host key verification failed.')).toBeVisible();
      const other = `${LINE}Other`;
      fireEvent.change(field(), { target: { value: other } });
      send('Try again');
      await waitFor(() => expect(toast.success).toHaveBeenCalledWith('2 setups prepared'));
      expect(kept.configuration).toEqual({ known_hosts: other });
    });

    it('keeps what was typed with why the key was not saved', async () => {
      vi.mocked(api.saveComputeConnection).mockRejectedValue(
        new APIError('invalid_host_keys', 'Line 1 is not a host key.', 422),
      );
      await open();
      fill();
      fireEvent.change(field(), { target: { value: 'nonsense' } });
      send();
      expect(await screen.findByRole('alert')).toHaveTextContent('Line 1 is not a host key.');
      expect(field()).toHaveValue('nonsense');
      expect(sent()).toHaveLength(0);
    });

    it('starts from the ones it has when none of them is for the machine', async () => {
      const saved = '[control.example.org]:2222 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5';
      keep({
        configuration: { known_hosts: saved },
        host_keys: [hostKey(['[control.example.org]:2222'])],
      });
      await open();
      fill();
      // On port 22 an entry for port 2222 is not this machine's.
      expect(screen.getByText(/^None of the verified host keys on servers is for/)).toBeVisible();
      expect(field()).toHaveValue(saved);
      expect(prepare()).toHaveAttribute('aria-disabled', 'true');
      type('SSH port', '2222');
      expect(screen.queryByLabelText('Verified SSH host keys')).not.toBeInTheDocument();
      expect(prepare()).toHaveAttribute('aria-disabled', 'false');
      // An address or port that the run refuses is left to it.
      type('SSH port', '');
      expect(screen.queryByLabelText('Verified SSH host keys')).not.toBeInTheDocument();
    });

    it('says so when the ones it has cannot be read', async () => {
      keep({ configuration: { known_hosts: '???' }, unreadable_host_keys: 1 });
      await open();
      expect(
        screen.getByText(/^None of the verified host keys on servers can be read/),
      ).toBeVisible();
      expect(field()).toHaveValue('???');
    });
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

  it('says which of two setups with one name is removed', async () => {
    answer({ setups: ['one', 'two'].map((id) => setup(id, { label: 'Server 1' })) });
    vi.mocked(api.removeComputeSetup).mockResolvedValueOnce({ control_plane: null });
    render(<ServerSetupPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Actions for Server 1 · two' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Remove' }));
    const dialog = screen.getByRole('dialog', { name: 'Remove Server 1 · two?' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Server 1 · two removed'));
    expect(api.removeComputeSetup).toHaveBeenLastCalledWith('two', 3);
  });
});
