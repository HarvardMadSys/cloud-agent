// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// Setup notices have their own tests; this page uses a configured deployment.
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({
    revision: 1,
    definitions: [],
    values: {},
    secret_configured: {},
    setup: { required: false, groups: [], bootstrap_missing: [] },
  }),
}));

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ReactNode } from 'react';

import type { AgentRunnerHostPool } from '@/lib/api/admin';
import type { AgentAccessApi } from '@/lib/api/session';
import { APIError } from '@/lib/utils/errors';

const auth = vi.hoisted(() => ({ role: 'admin', access: undefined as AgentAccessApi | undefined }));
const computeServerInventory = vi.hoisted(() => ({
  current: null as Record<string, unknown> | null,
}));
beforeEach(() => {
  auth.access = { allowed: true, permissions: ['agent.use', 'agent.admin'] };
  computeServerInventory.current = null;
});

vi.mock('@/components/providers', () => ({
  useAuth: () => ({
    state: { user: { user_name: 'Ada', role: auth.role, agent_access: auth.access } },
  }),
}));

// Use the real permission check so denied cases cannot pass through a stub.
vi.mock('@/components/providers/AuthProvider', async () => {
  const actual = await vi.importActual<typeof import('@/components/providers/AuthProvider')>(
    '@/components/providers/AuthProvider',
  );
  return { ...actual };
});

vi.mock('@/lib/api/admin', () => ({
  getAgentRunnerHosts: vi.fn(),
  getAgentRunnerHostCapacityHistory: vi.fn(),
  setActiveAgentRunnerHost: vi.fn(),
  forgetAgentRunnerHost: vi.fn(),
  undrainAgentRunnerHost: vi.fn(),
  removeAgentRunnerHost: vi.fn(),
  setAgentRunnerHostSlots: vi.fn(),
  setAgentRunnerHostSettings: vi.fn(),
  MIN_HOST_SLOTS: 2,
  MAX_HOST_SLOTS: 128,
}));

import {
  forgetAgentRunnerHost,
  getAgentRunnerHostCapacityHistory,
  getAgentRunnerHosts,
  removeAgentRunnerHost,
  setActiveAgentRunnerHost,
  setAgentRunnerHostSettings,
  setAgentRunnerHostSlots,
  undrainAgentRunnerHost,
} from '@/lib/api/admin';

import AdminHostsPage from './page';
import { chooseOption, openSelect, optionNames } from '@/components/ui/__tests__/select';
import { answerConfirmations } from '@/test/dialogs';

// Exercise the parent's Host commands and polling through its scoped render contract.
// ComputeResources.test verifies the real drawer selection and navigation.
vi.mock('./ComputeResources', async () => {
  const { useEffect } = await vi.importActual<typeof import('react')>('react');
  type Props = Partial<Record<'banners' | 'footer' | 'placementControl', ReactNode>> & {
    header?: (actions: ReactNode) => ReactNode;
    renderHostControls: (hosts: string[]) => ReactNode;
    serverGroups?: { members: { host: string }[] }[];
    onInventory?: (snapshot: Record<string, unknown>) => void;
  };
  function MockComputeResources(props: Props) {
    const { renderHostControls, serverGroups, onInventory } = props;
    const inventorySnapshot = computeServerInventory.current;
    useEffect(() => {
      if (inventorySnapshot !== null) onInventory?.(inventorySnapshot);
    }, [inventorySnapshot, onInventory]);
    return (
      <section aria-label="Servers">
        {props.header?.(null)}
        {props.banners}
        {props.placementControl}
        {renderHostControls(
          (serverGroups ?? []).flatMap((server) => server.members.map((host) => host.host)),
        )}
        {props.footer}
      </section>
    );
  }

  return { default: MockComputeResources };
});

const mocked = {
  list: getAgentRunnerHosts as unknown as ReturnType<typeof vi.fn>,
  history: getAgentRunnerHostCapacityHistory as unknown as ReturnType<typeof vi.fn>,
  pin: setActiveAgentRunnerHost as unknown as ReturnType<typeof vi.fn>,
  undrain: undrainAgentRunnerHost as unknown as ReturnType<typeof vi.fn>,
  forget: forgetAgentRunnerHost as unknown as ReturnType<typeof vi.fn>,
  remove: removeAgentRunnerHost as unknown as ReturnType<typeof vi.fn>,
  slots: setAgentRunnerHostSlots as unknown as ReturnType<typeof vi.fn>,
  serverSettings: setAgentRunnerHostSettings as unknown as ReturnType<typeof vi.fn>,
};

const GIB = 1024 ** 3;
const RUNNER_A_EPOCH = '11111111-1111-4111-8111-111111111111';

function inventory(over: Record<string, unknown> = {}) {
  return {
    namespace: 'example-agent-kata',
    status: 'available',
    running: 3,
    stopped: 7,
    other_states: { created: 0, paused: 0, restarting: 0, removing: 0, dead: 0 },
    reason: null,
    duplicate_sandbox_id: false,
    ...over,
  };
}

function capacity(over: Record<string, unknown> = {}) {
  return {
    schema_version: 1,
    source: 'linux_host_proc_and_docker_list',
    sample_id: 'sample-1',
    linux_boot_id: 'boot-a',
    cpu_percent: 37.24,
    cpu_logical_count: 32,
    cpu_window_seconds: 30,
    cpu_missing_reason: null,
    memory_total_bytes: 128 * GIB,
    memory_available_bytes: 86 * GIB,
    memory_used_bytes: 42 * GIB,
    memory_used_percent: 32.8,
    memory_missing_reason: null,
    // A measured storage block, so the Storage column has something to render
    // in the fixtures that do not override it. The byte figures are consistent
    // the way the control plane derives them: used = total - free, and the
    // percentage is used / (used + available).
    storage_total_bytes: 1000 * GIB,
    storage_free_bytes: 665 * GIB,
    storage_available_bytes: 650 * GIB,
    storage_used_bytes: 335 * GIB,
    storage_used_percent: 100 * (335 / (335 + 650)),
    storage_source: 'linux_overlay_root_statvfs',
    storage_target: '/mnt/agent-docker',
    storage_missing_reason: null,
    inventory: inventory(),
    received_at: '2026-09-11T12:34:31Z',
    sampled_at: '2026-09-11T12:34:01Z',
    sample_age_seconds: 12,
    freshness: 'fresh',
    ...over,
  };
}

function host(over: Partial<Record<string, unknown>> = {}) {
  return {
    host: 'runner-a',
    active: false,
    first_seen_at: '2026-08-01T00:00:00Z',
    last_seen_at: '2026-08-05T00:00:00Z',
    seconds_since_seen: 12,
    status: 'online',
    enrolled: true,
    labels: {},
    capabilities: ['kata'],
    slots_total: 4,
    slots_used: 0,
    slots_desired: null,
    settings_desired: {},
    launch_error: '',
    runner_version: '1.2.3',
    sandbox_manager_url: 'http://runner-a:8092',
    last_heartbeat_at: '2026-08-05T00:00:00Z',
    sandbox_runtime: 'io.containerd.kata.v2',
    sandbox_image_digest: 'freeinference-cloud-agent-job@sha256:abcdef0123456789',
    runtime_versions: { 'claude-code': '2.1.220' },
    runtime_versions_available: { 'claude-code': ['2.1.220', '2.1.235'] },
    capacity_epoch: RUNNER_A_EPOCH,
    capacity: null,
    ...over,
  };
}

function pool(
  hosts: unknown[],
  active: string | null = null,
  runtimeVersions: Record<string, string> = {},
): AgentRunnerHostPool {
  return {
    host_settings_revision: 0,
    hosts: hosts as AgentRunnerHostPool['hosts'],
    active_host: active,
    runtime_versions: runtimeVersions,
    execution_profile: 'untrusted-kata-v1',
    observed_at: '2026-09-11T12:34:31Z',
    host_settings: {},
    host_setting_definitions: [],
  };
}

const at = (minute: number): string =>
  new Date(Date.UTC(2026, 8, 11, 12, minute, 30)).toISOString();

function historyPoint(minute: number, cpu: number | null, over: Record<string, unknown> = {}) {
  return {
    bucket_at: new Date(Date.UTC(2026, 8, 11, 12, minute, 0)).toISOString(),
    sampled_at: cpu === null ? null : at(minute),
    linux_boot_id: 'boot-a',
    cpu_percent: cpu,
    cpu_logical_count: 32,
    cpu_window_seconds: 30,
    cpu_missing_reason: null,
    memory_total_bytes: 128 * GIB,
    memory_available_bytes: 86 * GIB,
    memory_used_bytes: 42 * GIB,
    memory_used_percent: cpu === null ? null : 32.8,
    memory_missing_reason: null,
    ...over,
  };
}

function history(over: Record<string, unknown> = {}) {
  return {
    host: 'runner-a',
    capacity_epoch: RUNNER_A_EPOCH,
    since: new Date(Date.UTC(2026, 8, 11, 12, 0, 0)).toISOString(),
    until: new Date(Date.UTC(2026, 8, 11, 12, 5, 0)).toISOString(),
    observed_at: new Date(Date.UTC(2026, 8, 11, 12, 5, 40)).toISOString(),
    resolution_seconds: 60,
    semantics: 'sampled_observation',
    points: [0, 1, 2, 3, 4, 5].map((minute) => historyPoint(minute, 10 + minute * 10)),
    ...over,
  };
}

/** jsdom's `document.hidden` is read-only; the page reads it every poll. */
function setDocumentHidden(hidden: boolean): void {
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden });
}

function renderPage() {
  return render(<AdminHostsPage />);
}

describe('AdminHostsPage', () => {
  beforeEach(() => {
    auth.role = 'admin';
    Object.values(mocked).forEach((m) => m.mockReset());
    mocked.list.mockResolvedValue(pool([host()]));
    mocked.history.mockResolvedValue(history());
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    setDocumentHidden(false);
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('keeps placement inside Servers and puts global configuration in Settings', async () => {
    renderPage();
    const servers = screen.getByRole('region', { name: 'Servers' });
    const location = within(servers).getByLabelText('New sandbox location');
    expect(screen.queryByRole('heading', { name: 'Global settings' })).not.toBeInTheDocument();
    const server = await screen.findByRole('rowheader', { name: 'runner-a' });
    expect(screen.getByRole('link', { name: 'sandbox defaults' })).toHaveAttribute(
      'href',
      '/admin/settings?tab=sandbox',
    );
    expect(screen.queryByLabelText('Claude Code')).not.toBeInTheDocument();
    expect(screen.queryByText('Harness version')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Turn time limit for all servers')).not.toBeInTheDocument();
    expect(
      location.compareDocumentPosition(server) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    // Enrolment is not offered, on purpose: it binds a credential to a machine
    // so it cannot claim to be another one, and every runner in this pool is
    // ours. The endpoint and its client are untouched for the rare new host.
    expect(screen.queryByRole('button', { name: 'Issue token' })).not.toBeInTheDocument();
    expect(screen.queryByText(/enrol/i)).not.toBeInTheDocument();
  });

  it('admits a free account granted Agent administration', async () => {
    auth.role = 'free';
    renderPage();
    expect(await screen.findByRole('rowheader', { name: 'runner-a' })).toBeInTheDocument();
    expect(mocked.list).toHaveBeenCalledTimes(1);
  });

  it('renders a host whose optional pool fields are all null or empty', async () => {
    // Every optional pool field null or empty: the page must still render this host.
    mocked.list.mockResolvedValue(
      pool([
        host({
          host: 'bare-box',
          enrolled: false,
          capabilities: [],
          slots_total: null,
          runner_version: null,
        }),
      ]),
    );
    renderPage();

    expect(await screen.findByText('bare-box')).toBeInTheDocument();
    // No ceiling declared: the quota says so instead of inventing a free count.
    expect(screen.getByText('Limit not set')).toBeInTheDocument();
    expect(screen.queryByText(/free/)).not.toBeInTheDocument();
  });

  it('shows one server and only its Kata capacity without placement controls', async () => {
    mocked.list.mockResolvedValue(
      pool(
        [
          host({
            host: 'gpu-box',
            labels: { physical_host: 'gpu-box' },
            sandbox_runtime: 'runc',
            slots_total: 3,
          }),
          host({
            host: 'gpu-box-kata',
            labels: { physical_host: 'gpu-box' },
            active: true,
            slots_total: 3,
          }),
          host({ host: 'spark2', status: 'disabled', sandbox_runtime: null }),
        ],
        'gpu-box-kata',
      ),
    );
    renderPage();
    const row = (await screen.findByRole('rowheader', { name: 'gpu-box' })).closest('tr')!;
    expect(within(row).getByText('0 / 3 in use')).toBeInTheDocument();
    expect(within(row).getByText('3 free')).toBeInTheDocument();
    expect(screen.queryByText('Execution environment')).not.toBeInTheDocument();
    expect(screen.queryByText('Standard (runc)')).not.toBeInTheDocument();
    expect(screen.queryByText('pinned')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Any host' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Pin' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('New sandbox location')).toBeInTheDocument();
    expect(within(row).queryByRole('button', { name: 'Pause new work' })).not.toBeInTheDocument();
    mocked.remove.mockResolvedValue(pool([]));
    fireEvent.click(within(row).getByRole('button', { name: 'Remove from pool' }));
    await waitFor(() => expect(mocked.remove).toHaveBeenCalledWith('gpu-box-kata', false));
  });

  it('keeps the multi-server selector visible after choosing Automatic', async () => {
    const rows = [host({ active: true }), host({ host: 'runner-b' })];
    mocked.list.mockResolvedValue(pool(rows, 'runner-a'));
    mocked.pin.mockResolvedValue(pool([host(), host({ host: 'runner-b' })]));
    renderPage();
    const select = await screen.findByLabelText('New sandbox location');
    expect(select).toHaveTextContent('runner-a');
    chooseOption(select, 'Automatic — available servers');
    await waitFor(() => expect(mocked.pin).toHaveBeenCalledWith(null));
    expect(screen.getByLabelText('New sandbox location')).toHaveTextContent(/^Automatic/);
    expect(await screen.findByRole('status')).toHaveTextContent('assigned automatically');
  });

  it('selects the exact Host when a physical server has multiple ready environments', async () => {
    const rows = [
      host({ host: 'gpu-kata-a', labels: { physical_host: 'gpu-box' } }),
      host({ host: 'gpu-kata-b', labels: { physical_host: 'gpu-box' } }),
    ];
    mocked.list.mockResolvedValue(pool(rows));
    mocked.pin.mockResolvedValue(pool(rows, 'gpu-kata-b'));
    renderPage();
    const select = await screen.findByLabelText('New sandbox location');
    await waitFor(() => expect(optionNames(select)).toHaveLength(3));
    chooseOption(select, 'gpu-box / gpu-kata-b');
    await waitFor(() => expect(mocked.pin).toHaveBeenCalledWith('gpu-kata-b'));
    expect(select).toHaveTextContent('gpu-box / gpu-kata-b');
  });

  it('allows clearing a stale selection even with only one available server', async () => {
    mocked.list.mockResolvedValue(
      pool([host(), host({ host: 'old', status: 'disabled', active: true })], 'old'),
    );
    mocked.pin.mockResolvedValue(pool([host()]));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Clear unavailable selection' }));
    await waitFor(() => expect(mocked.pin).toHaveBeenCalledWith(null));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    expect(screen.getByLabelText('New sandbox location')).toBeInTheDocument();
  });

  it('keeps a fixed server visible if it becomes unavailable', async () => {
    mocked.list.mockResolvedValue(
      pool(
        [
          host({ status: 'offline', active: true }),
          host({ host: 'runner-b' }),
          host({ host: 'runner-c' }),
        ],
        'runner-a',
      ),
    );
    renderPage();
    const select = await screen.findByLabelText('New sandbox location');
    expect(select).toHaveTextContent('Selected server unavailable');
    const option = within(openSelect(select)).getByRole('option', { name: /unavailable/ });
    expect(option).toHaveAttribute('aria-disabled', 'true');
  });

  it('counts busy servers as placement choices and excludes disabled servers', async () => {
    mocked.list.mockResolvedValue(
      pool([
        host({ slots_used: 4 }),
        host({ host: 'runner-b', slots_used: 4 }),
        host({ host: 'disabled', status: 'disabled' }),
      ]),
    );
    renderPage();
    const select = await screen.findByLabelText('New sandbox location');
    expect(optionNames(select)).toEqual(['Automatic — available servers', 'runner-a', 'runner-b']);
  });

  it('removes a busy host once its turns finish, without asking or touching the pin', async () => {
    mocked.list.mockResolvedValue(pool([host({ slots_used: 2 })]));
    mocked.remove.mockResolvedValue(
      pool([host({ status: 'draining', removal_pending: true, slots_used: 2 })]),
    );
    const confirm = answerConfirmations();
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: 'Remove from pool' }));

    await waitFor(() => expect(mocked.remove).toHaveBeenCalledWith('runner-a', false));
    expect(confirm).not.toHaveBeenCalled();
    expect(mocked.pin).not.toHaveBeenCalled();
    expect(await screen.findByText('removing')).toBeInTheDocument();
    expect(screen.getByText('2 turns or environment runs left')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('when its 2 turns or environment runs');
    expect(screen.queryByText('draining')).not.toBeInTheDocument();
  });

  it('cancels a pending removal by putting the host back to work', async () => {
    mocked.list.mockResolvedValue(
      pool([host({ status: 'draining', removal_pending: true, slots_used: 1 })]),
    );
    mocked.undrain.mockResolvedValue(pool([host()]));
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: 'Cancel removal' }));

    await waitFor(() => expect(mocked.undrain).toHaveBeenCalledWith('runner-a'));
    expect(await screen.findByRole('button', { name: 'Remove from pool' })).toBeInTheDocument();
  });

  it('names a deployment drain as an update and offers no way to undo it', async () => {
    mocked.list.mockResolvedValue(
      pool([host({ status: 'draining', drain_fence_active: true, slots_used: 1 })]),
    );
    renderPage();

    expect(await screen.findByText('updating')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Resume new work' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Cancel removal' })).not.toBeInTheDocument();
  });

  it('forgets only a disabled Host record after explaining the scope', async () => {
    mocked.list.mockResolvedValue(pool([host({ host: 'retired', status: 'disabled' })]));
    mocked.forget.mockResolvedValue(pool([]));
    const confirm = answerConfirmations();
    renderPage();
    fireEvent.click(await screen.findByText('Unavailable servers and removed Host records'));
    fireEvent.click(await screen.findByRole('button', { name: 'Forget retired' }));
    await waitFor(() => expect(mocked.forget).toHaveBeenCalledWith('retired'));
    expect(confirm).toHaveBeenCalledWith(
      expect.stringContaining('leaves the machine and its files intact'),
    );
    expect(await screen.findByRole('status')).toHaveTextContent(
      'machine and its files were not deleted',
    );
  });

  it('keeps a record visible when retained dependencies block forgetting', async () => {
    mocked.list.mockResolvedValue(pool([host({ host: 'retired', status: 'disabled' })]));
    mocked.forget.mockRejectedValue(
      new APIError('resource_bound', 'Retained sandboxes block forgetting.', 409),
    );
    answerConfirmations();
    renderPage();
    fireEvent.click(await screen.findByText('Unavailable servers and removed Host records'));
    fireEvent.click(await screen.findByRole('button', { name: 'Forget retired' }));
    expect(await screen.findByRole('status')).toHaveTextContent(
      'Retained sandboxes block forgetting.',
    );
    expect(screen.getByRole('button', { name: 'Forget retired' })).toBeInTheDocument();
  });

  it('makes the operator confirm before forcing a removing host out, and says why', async () => {
    mocked.list.mockResolvedValue(
      pool([host({ status: 'draining', removal_pending: true, slots_used: 2 })]),
    );
    const confirm = answerConfirmations(false);
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: 'Remove now' }));

    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    // The consequence has to be in the prompt: force ends the host's running
    // turns now, requeueing them or marking a chat lost, and its environment runs fail.
    expect(confirm.mock.calls[0][0]).toMatch(/Removing it now ends the turns.*prebuilds fail/);
    expect(mocked.remove).not.toHaveBeenCalled();

    confirm.mockReturnValue(true);
    mocked.remove.mockResolvedValue(pool([]));
    fireEvent.click(screen.getByRole('button', { name: 'Remove now' }));
    await waitFor(() => expect(mocked.remove).toHaveBeenCalledWith('runner-a', true));
  });

  it('asks before removing a host whose sandboxes cannot move, and removes it only on yes', async () => {
    mocked.remove.mockRejectedValueOnce(
      new APIError('no_move_target', 'No other server can take the sandboxes', 409),
    );
    const confirm = answerConfirmations(false);
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: 'Remove from pool' }));

    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    expect(confirm.mock.calls[0][0]).toMatch(/Add another server first/);
    expect(mocked.remove).toHaveBeenCalledTimes(1);

    mocked.remove.mockRejectedValueOnce(
      new APIError('no_move_target', 'No other server can take the sandboxes', 409),
    );
    mocked.remove.mockResolvedValueOnce(pool([]));
    confirm.mockReturnValue(true);
    fireEvent.click(screen.getByRole('button', { name: 'Remove from pool' }));

    await waitFor(() => expect(mocked.remove).toHaveBeenCalledWith('runner-a', false, true));
  });

  it.each([
    [
      'cannot_move',
      /a checkpoint failed or the server fell silent while they ran, so they cannot move/,
    ],
    ['checkpoints_off', /Checkpoints are off, .* Turn them on first/],
    ['settings_not_applied', /has not applied the latest checkpoint settings yet, .* Try again/],
  ])('says why sandboxes would stay (%s), and removes only on yes', async (code, reason) => {
    mocked.remove.mockRejectedValueOnce(new APIError(code, 'They cannot move', 409));
    mocked.remove.mockResolvedValueOnce(pool([]));
    const confirm = answerConfirmations();
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: 'Remove from pool' }));

    await waitFor(() => expect(mocked.remove).toHaveBeenCalledWith('runner-a', false, true));
    expect(confirm.mock.calls[0][0]).toMatch(reason);
  });

  it('shows the sandboxes a moving removal cannot move', async () => {
    mocked.list.mockResolvedValue(
      pool([
        host({
          status: 'draining',
          removal_pending: true,
          removal_moves_out: true,
          sandboxes_left: 0,
          sandboxes_unmovable: 2,
          slots_used: 0,
        }),
      ]),
    );
    renderPage();

    expect(
      await screen.findByText(
        'Moving out: 0 sandboxes, 0 turns or environment runs left; 2 cannot move, remove again to leave them',
      ),
    ).toBeInTheDocument();
  });

  it('warns when the pinned host has gone quiet', async () => {
    mocked.list.mockResolvedValue(
      pool([host({ active: true, seconds_since_seen: 3600 })], 'runner-a'),
    );
    renderPage();

    expect(await screen.findByText(/may be unavailable/)).toBeInTheDocument();
    expect(screen.getByText(/^runner-a last reported 1h ago\./)).toBeInTheDocument();
  });

  it('does not warn when an unpinned host is quiet — nothing depends on it', async () => {
    mocked.list.mockResolvedValue(pool([host({ seconds_since_seen: 3600 })], null));
    renderPage();

    await screen.findByRole('rowheader', { name: 'runner-a' });
    expect(screen.queryByText(/may be unavailable/)).not.toBeInTheDocument();
  });

  it('clears everything and refuses the page when access is revoked mid-session', async () => {
    mocked.list.mockRejectedValueOnce(new APIError('FORBIDDEN', 'revoked', 403));
    renderPage();

    expect(await screen.findByText('Admin access required')).toBeInTheDocument();
    expect(screen.queryByRole('rowheader', { name: 'runner-a' })).not.toBeInTheDocument();
  });
});

describe('capacity columns', () => {
  beforeEach(() => {
    auth.role = 'admin';
    Object.values(mocked).forEach((m) => m.mockReset());
    mocked.history.mockResolvedValue(history());
  });

  afterEach(cleanup);

  it('reports load, quota and retained sandboxes beside the status', async () => {
    mocked.list.mockResolvedValue(
      pool([
        host({
          slots_used: 2,
          slots_total: 3,
          capacity: capacity(),
        }),
      ]),
    );
    renderPage();

    const row = (await screen.findByRole('rowheader', { name: 'runner-a' })).closest('tr')!;
    expect(within(row).getByText('2 / 3 in use')).toBeInTheDocument();
    expect(within(row).getByText('1 free')).toBeInTheDocument();
    expect(within(row).getByText('37%')).toBeInTheDocument();
    expect(within(row).getByText('32 logical CPUs')).toBeInTheDocument();
    expect(within(row).getByText('33% · 42 / 128 GiB')).toBeInTheDocument();
    expect(within(row).getByText('86 GiB available')).toBeInTheDocument();
    // Storage sits between memory and the sandbox count, on the same
    // observation: 335 / (335 + 650) is 34.01%, and the table rounds it up
    // where the two figures beside it round to nearest.
    expect(within(row).getByText('35% · 335 / 1000 GiB')).toBeInTheDocument();
    expect(within(row).getByText('650 GiB available')).toBeInTheDocument();
    expect(within(row).getByText('3 running · 7 stopped')).toBeInTheDocument();
    // Sampling age and heartbeat age are both implementation details, not
    // fleet facts that need a permanent column.
    expect(within(row).queryByText('12s ago')).not.toBeInTheDocument();
    expect(screen.queryByText('Observed')).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: /heartbeat|reported|seen/i })).toBeNull();
    // Each load figure carries a bar on the chart's own 0-100 scale, so the
    // fleet is read down the column without reading the numbers. The bar is
    // the unrounded reading, which is why it is not 37.
    expect(
      within(row).getByText('37%').closest('div')!.querySelector('span[aria-hidden] > span'),
    ).toHaveStyle({ width: '37.24%' });
    expect(
      within(row)
        .getByText('35% · 335 / 1000 GiB')
        .closest('div')!
        .querySelector('span[aria-hidden] > span'),
    ).toHaveStyle({ width: `${100 * (335 / 985)}%` });
  });

  it('asks a host for a number of turns and shows it as applying until the host confirms', async () => {
    mocked.list.mockResolvedValue(pool([host({ slots_total: 4, slots_used: 1 })]));
    mocked.slots.mockResolvedValue(
      pool([host({ slots_total: 4, slots_used: 1, slots_desired: 6 })]),
    );
    renderPage();

    const input = await screen.findByLabelText('Turns at once for runner-a');
    // Pre-filled with what the host runs, so Apply without typing asks for
    // what is already true rather than for a surprise.
    expect(input).toHaveValue(4);
    fireEvent.change(input, { target: { value: '6' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));

    await waitFor(() => expect(mocked.slots).toHaveBeenCalledWith('runner-a', 6));
    const row = (await screen.findByRole('rowheader', { name: 'runner-a' })).closest('tr')!;
    // The host's own number still bounds the ceiling until it confirms, and
    // the row says the saved one is on its way rather than in force.
    expect(await within(row).findByText('1 / 4 in use')).toBeInTheDocument();
    expect(within(row).getByText('3 free · applying 6')).toBeInTheDocument();
    // The row is the whole confirmation: no banner restates it, and the
    // mechanics (heartbeats, when raising applies) stay on hover, not on
    // the page.
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(within(row).queryByText(/next heartbeat/)).not.toBeInTheDocument();
    expect(within(row).getByText('1 / 4 in use').closest('div')).toHaveAttribute(
      'title',
      expect.stringContaining('next heartbeat'),
    );
  });

  it('keeps autoscaler-managed slot capacity visible without a manual editor', async () => {
    computeServerInventory.current = {
      allocations: [
        {
          id: 'resource-a',
          name: 'Autoscaled CloudLab',
          nodes: [{ hosts: ['runner-a'] }],
          blocked_reasons: [
            {
              code: 'autoscaling_managed',
              message: 'Lifecycle is managed by CloudLab autoscaling.',
            },
          ],
        },
      ],
      hosts: [{ host: 'runner-a', allocation_id: 'resource-a' }],
      active_host: null,
      observed_at: '2026-10-11T12:34:31Z',
    };
    mocked.list.mockResolvedValue(pool([host({ slots_total: 4, slots_used: 1 })]));
    renderPage();

    const explanation = await screen.findByText('Set by auto-scaling');
    const row = screen.getByRole('rowheader', { name: 'runner-a' }).closest('tr')!;
    expect(within(row).getByText('1 / 4 in use')).toBeInTheDocument();
    expect(explanation).toBeInTheDocument();
    expect(within(row).queryByLabelText('Turns at once for runner-a')).not.toBeInTheDocument();
    expect(within(row).queryByRole('button', { name: 'Apply' })).not.toBeInTheDocument();
    expect(mocked.slots).not.toHaveBeenCalled();
  });

  it('refuses a number outside the protocol bounds without asking the control plane', async () => {
    mocked.list.mockResolvedValue(pool([host()]));
    renderPage();

    const input = await screen.findByLabelText('Turns at once for runner-a');
    fireEvent.change(input, { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    fireEvent.change(input, { target: { value: '129' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));

    expect(mocked.slots).not.toHaveBeenCalled();
  });

  it('counts turns finishing above a limit that came down', async () => {
    mocked.list.mockResolvedValue(
      pool([host({ slots_total: 5, slots_used: 5, slots_desired: 2 })]),
    );
    renderPage();

    const row = (await screen.findByRole('rowheader', { name: 'runner-a' })).closest('tr')!;
    expect(within(row).getByText('5 / 2 in use')).toBeInTheDocument();
    expect(within(row).getByText('0 free · applying 2 · 3 finishing')).toBeInTheDocument();
    // No reset: the saved number is simply the number the host is asked for.
    expect(within(row).getByLabelText('Turns at once for runner-a')).toHaveValue(2);
    expect(screen.queryByRole('button', { name: 'Host default' })).not.toBeInTheDocument();
  });

  it.each([
    ['not claiming', { launch_error: '3 turns in a row could not be started (image is broken)' }],
    ['no new chats', { new_sandbox_error: 'sandbox storage has 900 MiB available' }],
  ])('shows why a host with room is %s', async (note, reported) => {
    mocked.list.mockResolvedValue(pool([host({ slots_total: 3, slots_used: 0, ...reported })]));
    renderPage();

    const row = (await screen.findByRole('rowheader', { name: 'runner-a' })).closest('tr')!;
    expect(within(row).getByText(`3 free · ${note}`)).toBeInTheDocument();
    const [reason] = Object.values(reported);
    expect(await within(row).findByRole('alert')).toHaveTextContent(reason);
  });

  it('warns about a server running untrusted sandboxes without a disk quota', async () => {
    mocked.list.mockResolvedValue(
      pool([
        host({ host: 'unbounded', untrusted_without_disk_quota: true }),
        host({ host: 'bounded', untrusted_without_disk_quota: false }),
      ]),
    );
    renderPage();

    const unbounded = (await screen.findByRole('rowheader', { name: 'unbounded' })).closest('tr')!;
    const warning = within(unbounded).getByText('No container disk quota');
    expect(warning).toHaveAttribute('role', 'status');
    expect(warning.getAttribute('title')).toContain('Set Container disk above 0');
    const bounded = screen.getByRole('rowheader', { name: 'bounded' }).closest('tr')!;
    expect(within(bounded).queryByText('No container disk quota')).not.toBeInTheDocument();
  });
});
