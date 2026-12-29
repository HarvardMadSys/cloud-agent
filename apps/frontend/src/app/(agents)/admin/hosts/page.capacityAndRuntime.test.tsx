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

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ReactNode } from 'react';

import type { AgentRunnerHostPool } from '@/lib/api/admin';
import type { AgentAccessApi } from '@/lib/api/session';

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

import { openAbout } from '../aboutTestFixtures';
import AdminHostsPage from './page';
import { chooseOption } from '@/components/ui/__tests__/select';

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
    sandbox_image_digest: 'cloud-agent-job@sha256:abcdef0123456789',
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

/** The expanded panel for a server, by the id its toggle points at. */
function panelFor(name = 'runner-a'): HTMLElement {
  const panel = document.getElementById(`capacity-panel-${name}`);
  if (panel === null) throw new Error(`no open capacity panel for ${name}`);
  return panel;
}

/** Waits for the row, then opens it. `vi.waitFor` also works under fake timers. */
async function openPanel(name = 'runner-a'): Promise<void> {
  const target = (): HTMLElement =>
    screen.getByRole('button', { name: `Show details for ${name}` });
  await vi.waitFor(() => expect(target()).toBeInTheDocument());
  fireEvent.click(target());
}

function renderPage() {
  return render(<AdminHostsPage />);
}

describe('capacity panel', () => {
  beforeEach(() => {
    auth.role = 'admin';
    Object.values(mocked).forEach((m) => m.mockReset());
    mocked.list.mockResolvedValue(pool([host({ capacity: capacity() })]));
    mocked.history.mockResolvedValue(history());
  });

  afterEach(() => {
    cleanup();
    setDocumentHidden(false);
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('opens one server at a time and closes again', async () => {
    mocked.list.mockResolvedValue(
      pool([
        host({ host: 'runner-a', labels: { physical_host: 'box-a' }, capacity: capacity() }),
        host({ host: 'runner-b', labels: { physical_host: 'box-b' }, capacity: capacity() }),
      ]),
    );
    renderPage();

    const toggleA = await screen.findByRole('button', { name: 'Show details for box-a' });
    const toggleB = screen.getByRole('button', { name: 'Show details for box-b' });
    expect(toggleA).toHaveAttribute('aria-expanded', 'false');

    fireEvent.click(toggleA);
    expect(screen.getByText('Capacity · box-a')).toBeInTheDocument();
    expect(toggleA).toHaveAttribute('aria-expanded', 'true');

    fireEvent.click(toggleB);
    expect(screen.queryByText('Capacity · box-a')).not.toBeInTheDocument();
    expect(screen.getByText('Capacity · box-b')).toBeInTheDocument();
    expect(toggleA).toHaveAttribute('aria-expanded', 'false');

    fireEvent.click(toggleB);
    expect(screen.queryByText('Capacity · box-b')).not.toBeInTheDocument();
  });

  it('opens a full-width panel on one hour of history and switches window on request', async () => {
    renderPage();
    await openPanel();

    // Storage is named in the header, and the expanded band is one cell
    // across all eight columns.
    const headers = screen.getAllByRole('columnheader').map((cell) => cell.textContent);
    expect(headers).toEqual([
      'Server',
      'Status',
      'Execution slots',
      'CPU',
      'Memory',
      'Storage',
      'Sandboxes',
      'Actions',
    ]);
    expect(document.querySelectorAll('td[colspan]')).toHaveLength(1);
    expect(document.querySelector('td[colspan]')).toHaveAttribute('colspan', '8');

    // A healthy single-source sandbox count is not repeated in the panel.
    const row = screen.getByRole('rowheader', { name: 'runner-a' }).closest('tr')!;
    expect(within(row).getByText('3 running · 7 stopped')).toBeInTheDocument();
    const panel = panelFor();
    expect(within(panel).getByText('Retained sandboxes')).not.toBeVisible();
    expect(within(panel).getByText('example-agent-kata')).not.toBeVisible();

    await waitFor(() =>
      expect(mocked.history).toHaveBeenCalledWith('runner-a', '1h', expect.anything()),
    );
    expect(await screen.findByRole('img', { name: 'CPU usage (%)' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Memory usage (%)' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Last 1h' })).toHaveAttribute('aria-pressed', 'true');
    // Sampling implementation details stay out of the charts' surroundings.
    expect(screen.queryByText(/^Oldest observation:/)).not.toBeInTheDocument();
    expect(screen.queryByText(/^Bucket:/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Each point is one observation/)).not.toBeInTheDocument();
    expect(screen.queryByText(/CPU averages the interval/)).not.toBeInTheDocument();
    // A control plane that defines no runtime settings offers no settings section.
    expect(screen.queryByRole('heading', { name: 'Sandbox' })).not.toBeInTheDocument();

    mocked.history.mockResolvedValue(
      history({ points: [historyPoint(0, 88), historyPoint(1, 89)] }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Last 6h' }));

    await waitFor(() =>
      expect(mocked.history).toHaveBeenCalledWith('runner-a', '6h', expect.anything()),
    );
    // Only the CPU curve reached 89; the memory fixture stays where it was.
    expect((await screen.findAllByText(/Highest observed in range: 89.0%/)).length).toBe(1);
  });

  it('lets an operator read the other enrollment behind one physical server', async () => {
    // A physical row can be two deployments, and they are never added: each
    // keeps its own curve, and the operator says which one they meant.
    mocked.list.mockResolvedValue(
      pool([
        host({
          host: 'gpu-box-kata',
          labels: { physical_host: 'gpu-box' },
          capacity: capacity({ sample_age_seconds: 5 }),
        }),
        host({
          host: 'gpu-box-runc',
          labels: { physical_host: 'gpu-box' },
          sandbox_runtime: 'runc',
          capacity_epoch: '33333333-3333-4333-8333-333333333333',
          capacity: capacity({
            sample_age_seconds: 400,
            freshness: 'stale',
            cpu_percent: 95,
            inventory: inventory({ namespace: 'example-agent-runc', running: 1, stopped: 2 }),
          }),
        }),
      ]),
    );
    renderPage();
    await openPanel('gpu-box');

    // The default is the enrollment the row's own numbers came from.
    const switcher = await screen.findByLabelText('Curve source');
    expect(switcher).toHaveTextContent('gpu-box-kata');
    await waitFor(() =>
      expect(mocked.history).toHaveBeenCalledWith('gpu-box-kata', '1h', expect.anything()),
    );

    mocked.history.mockClear();
    mocked.history.mockResolvedValue(
      history({ host: 'gpu-box-runc', capacity_epoch: '33333333-3333-4333-8333-333333333333' }),
    );
    chooseOption(switcher, 'gpu-box-runc');

    await waitFor(() =>
      expect(mocked.history).toHaveBeenCalledWith('gpu-box-runc', '1h', expect.anything()),
    );
    // Switching sources is not a re-enrollment.
    expect(screen.queryByText(/re-enrolled/)).not.toBeInTheDocument();
    // The curve is drawn under the window and generation it was asked for.
    expect((await screen.findAllByRole('img', { name: 'CPU usage (%)' })).length).toBeGreaterThan(
      0,
    );
  });

  it('discards a history answer that no longer matches the open panel', async () => {
    // A response for the previous window, carrying the previous generation,
    // lands after the operator has moved on. Drawing it would put one
    // machine's curve under another's title.
    mocked.history.mockImplementation(async (_host: string) =>
      history({ capacity_epoch: '22222222-2222-4222-8222-222222222222' }),
    );
    renderPage();
    await openPanel();

    await waitFor(() => expect(mocked.history).toHaveBeenCalled());
    // Nothing that arrived is shown, because nothing that arrived matches.
    await waitFor(() =>
      expect(screen.queryByText(/Highest observed in range/)).not.toBeInTheDocument(),
    );
    expect(
      await screen.findByText(/No history is available for this server yet/),
    ).toBeInTheDocument();
  });

  it('drops the cached curve and says so when the host re-enrolls', async () => {
    vi.useFakeTimers();
    let epoch = RUNNER_A_EPOCH;
    let cpu = 10;
    mocked.history.mockImplementation(async () =>
      history({
        capacity_epoch: epoch,
        points: [historyPoint(0, cpu), historyPoint(1, cpu)],
      }),
    );
    renderPage();
    await vi.waitFor(() =>
      expect(screen.getByRole('rowheader', { name: 'runner-a' })).toBeInTheDocument(),
    );
    await openPanel();
    await vi.waitFor(() =>
      expect(screen.getAllByText(/Highest observed in range: 10.0%/).length).toBe(1),
    );

    epoch = '33333333-3333-4333-8333-333333333333';
    cpu = 90;
    mocked.list.mockResolvedValue(pool([host({ capacity_epoch: epoch, capacity: capacity() })]));
    await vi.advanceTimersByTimeAsync(30_000);

    await vi.waitFor(() =>
      expect(screen.getByText(/history restarts from the new enrollment/)).toBeInTheDocument(),
    );
    await vi.waitFor(() =>
      expect(screen.getAllByText(/Highest observed in range: 90.0%/).length).toBe(1),
    );
  });

  it('polls the open panel, pauses both channels while the tab is hidden, and stops once closed', async () => {
    vi.useFakeTimers();
    renderPage();
    await vi.waitFor(() =>
      expect(screen.getByRole('rowheader', { name: 'runner-a' })).toBeInTheDocument(),
    );
    await openPanel();
    await vi.waitFor(() => expect(mocked.history).toHaveBeenCalledTimes(1));
    const poolCalls = mocked.list.mock.calls.length;

    setDocumentHidden(true);
    await vi.advanceTimersByTimeAsync(90_000);
    expect(mocked.history).toHaveBeenCalledTimes(1);
    expect(mocked.list).toHaveBeenCalledTimes(poolCalls);

    // Becoming visible again refreshes immediately rather than waiting out the
    // rest of an interval that ran while nobody was looking.
    setDocumentHidden(false);
    fireEvent(document, new Event('visibilitychange'));
    await vi.waitFor(() => expect(mocked.history).toHaveBeenCalledTimes(2));
    expect(mocked.list.mock.calls.length).toBeGreaterThan(poolCalls);

    // A closed panel stops polling its history.
    fireEvent.click(screen.getByRole('button', { name: 'Hide details for runner-a' }));
    await vi.advanceTimersByTimeAsync(90_000);
    expect(mocked.history).toHaveBeenCalledTimes(2);
  });

  it('keeps the enrollment it fell back to when nothing was measured yet', async () => {
    // Neither enrollment has reported capacity, so the panel opens on the
    // representative one. When the other starts reporting, the curve must not
    // follow it: the operator opened a server, not "whichever machine answers
    // next".
    vi.useFakeTimers();
    const onBox = (name: string, epoch: string, measured: boolean) =>
      host({
        host: name,
        labels: { physical_host: 'box' },
        capacity_epoch: epoch,
        capacity: measured ? capacity() : null,
      });
    mocked.list.mockResolvedValue(
      pool([onBox('box-a', 'epoch-a', false), onBox('box-b', 'epoch-b', false)]),
    );
    mocked.history.mockImplementation(async (name: string) =>
      history({ host: name, capacity_epoch: name === 'box-b' ? 'epoch-b' : 'epoch-a' }),
    );
    renderPage();
    await vi.waitFor(() =>
      expect(screen.getByRole('rowheader', { name: 'box' })).toBeInTheDocument(),
    );
    await openPanel('box');
    await vi.waitFor(() =>
      expect(mocked.history).toHaveBeenCalledWith('box-a', '1h', expect.anything()),
    );

    // box-b is the first to report; the choice made at open still stands.
    mocked.history.mockClear();
    mocked.list.mockResolvedValue(
      pool([onBox('box-a', 'epoch-a', false), onBox('box-b', 'epoch-b', true)]),
    );
    await vi.advanceTimersByTimeAsync(30_000);

    expect(mocked.history).toHaveBeenCalledWith('box-a', '1h', expect.anything());
    expect(mocked.history).not.toHaveBeenCalledWith('box-b', '1h', expect.anything());
  });

  it('does not offer a removed enrollment as a curve source', async () => {
    // One live environment and one that has been removed, sharing a physical
    // name. The retired row is not an alternative to switch to: showing it is
    // what turned this control into the server's own name with a suffix.
    mocked.list.mockResolvedValue(
      pool([
        host({
          host: 'rtx6000b-kata',
          labels: { physical_host: 'rtx6000b' },
          capacity: capacity(),
        }),
        host({
          host: 'rtx6000b',
          labels: { physical_host: 'rtx6000b' },
          status: 'disabled',
          capacity: null,
        }),
      ]),
    );
    renderPage();

    await openPanel('rtx6000b');

    // One enrollment is not a choice, so neither the control nor the identity
    // is shown: the heading above already names the server, and the enrollment
    // name differs from it only by a suffix.
    await vi.waitFor(() =>
      expect(mocked.history).toHaveBeenCalledWith('rtx6000b-kata', '1h', expect.anything()),
    );
    expect(screen.queryByLabelText('Curve source')).not.toBeInTheDocument();
    expect(screen.queryByText(/^Curve:/)).not.toBeInTheDocument();
  });

  it('moves off a source that is removed while the panel is open', async () => {
    // The operator had selected the second environment; it is removed a poll
    // later. The panel must fall back to a live one rather than keep asking
    // for the history of an enrollment it no longer offers.
    vi.useFakeTimers();
    const onBox = (name: string, status: string, sampledAt: string) =>
      host({
        host: name,
        labels: { physical_host: 'box' },
        status,
        capacity: capacity({ sampled_at: sampledAt }),
      });
    mocked.list.mockResolvedValue(
      pool([
        onBox('box-a', 'online', '2026-09-11T12:34:30Z'),
        onBox('box-b', 'online', '2026-09-11T12:34:00Z'),
      ]),
    );
    mocked.history.mockImplementation(async (name: string) => history({ host: name }));
    renderPage();

    await openPanel('box');
    await vi.waitFor(() => expect(screen.getByLabelText('Curve source')).toBeInTheDocument());
    chooseOption(screen.getByLabelText('Curve source'), 'box-b');
    await vi.waitFor(() =>
      expect(mocked.history).toHaveBeenCalledWith('box-b', '1h', expect.anything()),
    );

    mocked.history.mockClear();
    mocked.list.mockResolvedValue(
      pool([
        onBox('box-a', 'online', '2026-09-11T12:34:30Z'),
        host({
          host: 'box-b',
          labels: { physical_host: 'box' },
          status: 'disabled',
          capacity: null,
        }),
      ]),
    );
    await vi.advanceTimersByTimeAsync(30_000);

    await vi.waitFor(() =>
      expect(mocked.history).toHaveBeenCalledWith('box-a', '1h', expect.anything()),
    );
    // The history is read as often as the list, so the read due with this answer may still name
    // the removed source. The next one does not.
    mocked.history.mockClear();
    await vi.advanceTimersByTimeAsync(30_000);
    expect(mocked.history).toHaveBeenCalledWith('box-a', '1h', expect.anything());
    expect(mocked.history).not.toHaveBeenCalledWith('box-b', '1h', expect.anything());
    expect(screen.queryByLabelText('Curve source')).not.toBeInTheDocument();
  });
});

describe('polling and actions', () => {
  beforeEach(() => {
    auth.role = 'admin';
    Object.values(mocked).forEach((m) => m.mockReset());
    mocked.history.mockResolvedValue(history());
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('keeps the last good pool when refreshes fail, and expires its reading locally', async () => {
    vi.useFakeTimers();
    const clock = { ms: 1_000 };
    const spy = vi.spyOn(performance, 'now').mockImplementation(() => clock.ms);
    try {
      mocked.list.mockResolvedValueOnce(
        pool([host({ capacity: capacity({ sample_age_seconds: 12, freshness: 'fresh' }) })]),
      );
      renderPage();
      await vi.waitFor(() =>
        expect(screen.getByRole('rowheader', { name: 'runner-a' })).toBeInTheDocument(),
      );
      expect(screen.queryByText('Capacity stale')).not.toBeInTheDocument();

      mocked.list.mockRejectedValue(new Error('gateway down'));
      clock.ms += 30_000;
      await vi.advanceTimersByTimeAsync(30_000);

      // Stale numbers are a smaller lie than an empty page — but unlabelled
      // stale numbers are the lie, so the failure is stated.
      expect(screen.getByRole('rowheader', { name: 'runner-a' })).toBeInTheDocument();
      expect(screen.getByText('37%')).toBeInTheDocument();
      expect(screen.queryByText('gateway down')).not.toBeInTheDocument();
      expect(screen.getByText(/Refresh failed/)).toBeInTheDocument();

      // The server's `freshness` describes the moment it answered. Two minutes
      // of failing polls later the reading is 132 seconds old, and the page must
      // stop presenting it as current even though it no longer shows a live age.
      clock.ms += 90_000;
      await vi.advanceTimersByTimeAsync(90_000);

      expect(screen.getByText('Capacity stale')).toBeInTheDocument();
    } finally {
      spy.mockRestore();
    }
  });

  it('keeps the error and its Retry while polls fail with no pool to show', async () => {
    vi.useFakeTimers();
    // The first poll replaces a first read that never answers.
    mocked.list.mockReturnValueOnce(new Promise(() => {}));
    mocked.list.mockRejectedValue(new Error('gateway down'));
    renderPage();
    for (let poll = 0; poll < 2; poll += 1) {
      await act(() => vi.advanceTimersByTimeAsync(30_000));
      expect(screen.getByText('gateway down')).toBeInTheDocument();
      expect(screen.queryByText(/Refresh failed/)).not.toBeInTheDocument();
      expect(screen.queryByLabelText('Loading servers')).not.toBeInTheDocument();
    }
    mocked.list.mockResolvedValue(pool([host()]));
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByRole('rowheader', { name: 'runner-a' })).toBeInTheDocument();
    expect(screen.queryByText('gateway down')).not.toBeInTheDocument();
  });

  it('pins the curve source when the panel opens rather than following the newest reporter', async () => {
    // Two environments behind one physical name, both reporting. Left to pick
    // the newest fresh observation on every poll, the curve would swap between
    // them whenever they alternated — under one title, with no operator action
    // — and the epoch check would call the swap a re-enrollment.
    vi.useFakeTimers();
    // The source the row shows is the one sampled most recently, so the two
    // polls below swap which environment that is.
    const onBoxAt = (name: string, sampledAt: string, cpu: number) =>
      host({
        host: name,
        labels: { physical_host: 'box' },
        capacity: capacity({ sample_age_seconds: 5, cpu_percent: cpu, sampled_at: sampledAt }),
      });
    mocked.list.mockResolvedValue(
      pool([
        onBoxAt('box-a', '2026-09-11T12:34:30Z', 11),
        onBoxAt('box-b', '2026-09-11T12:34:00Z', 22),
      ]),
    );
    mocked.history.mockImplementation(async (name: string) => history({ host: name }));
    renderPage();

    await vi.waitFor(() =>
      expect(screen.getByRole('rowheader', { name: 'box' })).toBeInTheDocument(),
    );
    await openPanel('box');
    await vi.waitFor(() => {
      expect(mocked.history).toHaveBeenCalledWith('box-a', '1h', expect.anything());
      expect(screen.getByLabelText('Curve source')).toHaveTextContent('box-a');
    });

    // box-b becomes the newest reporter on the next poll.
    mocked.history.mockClear();
    mocked.list.mockResolvedValue(
      pool([
        onBoxAt('box-a', '2026-09-11T12:30:00Z', 11),
        onBoxAt('box-b', '2026-09-11T12:34:30Z', 22),
      ]),
    );
    await vi.advanceTimersByTimeAsync(30_000);

    expect(screen.getByLabelText('Curve source')).toHaveTextContent('box-a');
    expect(mocked.history).toHaveBeenCalledWith('box-a', '1h', expect.anything());
    expect(mocked.history).not.toHaveBeenCalledWith('box-b', '1h', expect.anything());
  });

  it('does not let a poll issued before an action overwrite the action result', async () => {
    vi.useFakeTimers();
    mocked.list.mockResolvedValueOnce(pool([host()]));
    renderPage();
    await vi.waitFor(() =>
      expect(screen.getByRole('rowheader', { name: 'runner-a' })).toBeInTheDocument(),
    );

    // A poll starts and hangs.
    let landPoll: (value: AgentRunnerHostPool) => void = () => {};
    mocked.list.mockImplementationOnce(
      () =>
        new Promise<AgentRunnerHostPool>((resolve) => {
          landPoll = resolve;
        }),
    );
    await vi.advanceTimersByTimeAsync(30_000);

    // The action answers first.
    mocked.remove.mockResolvedValue(
      pool([host({ status: 'draining', removal_pending: true, slots_used: 1 })]),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Remove from pool' }));
    await vi.waitFor(() =>
      expect(screen.getByRole('button', { name: 'Cancel removal' })).toBeInTheDocument(),
    );

    // The older read lands afterwards and must be discarded.
    landPoll(pool([host()]));
    await vi.advanceTimersByTimeAsync(0);
    expect(screen.getByRole('button', { name: 'Cancel removal' })).toBeInTheDocument();
  });
});

describe('runtime settings', () => {
  const definitions = [
    {
      key: 'agent_timeout_s',
      env: 'AGENT_TIMEOUT_S',
      label: 'Turn time limit',
      description: 'How long one agent turn may run before the host stops it.',
      unit: 'seconds',
      default: 3600,
      minimum: 60,
      maximum: 86400,
      scope: 'runner',
    },
    {
      key: 'terminal_max_sessions',
      env: 'AGENT_TERMINAL_MAX_SESSIONS',
      label: 'Terminals per server',
      description: 'How many interactive terminals one server may hold open at once.',
      unit: 'count',
      default: 64,
      minimum: 1,
      maximum: 4096,
      scope: 'sandbox_manager',
    },
  ] as AgentRunnerHostPool['host_setting_definitions'];

  function settingsHost(over: Partial<Record<string, unknown>> = {}) {
    return host({
      settings_applied: { agent_timeout_s: 3600, terminal_max_sessions: 64 },
      settings_local: { agent_timeout_s: 3600, terminal_max_sessions: 64 },
      ...over,
    });
  }

  function settingsPool(hosts: unknown[], values: Record<string, number> = {}) {
    return { ...pool(hosts), host_settings: values, host_setting_definitions: definitions };
  }

  beforeEach(() => {
    auth.role = 'admin';
    Object.values(mocked).forEach((m) => m.mockReset());
    mocked.history.mockResolvedValue(history());
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('shows what a server uses and where from, and sets a value for it alone', async () => {
    mocked.list.mockResolvedValue(
      settingsPool(
        [settingsHost({ settings_applied: { agent_timeout_s: 7200, terminal_max_sessions: 64 } })],
        { agent_timeout_s: 7200 },
      ),
    );
    mocked.serverSettings.mockResolvedValue(
      settingsPool([settingsHost({ settings_desired: { terminal_max_sessions: 8 } })], {
        agent_timeout_s: 7200,
      }),
    );
    renderPage();
    await openPanel();

    const panel = screen.getByRole('region', { name: 'Sandbox settings for runner-a' });
    const about = within(openAbout('Sandbox'));
    expect(about.getByRole('link', { name: 'Settings › Sandbox' })).toHaveAttribute(
      'href',
      '/admin/settings?tab=sandbox',
    );
    expect(screen.queryByLabelText('Turn time limit for all servers')).not.toBeInTheDocument();
    const timeout = within(panel)
      .getByRole('rowheader', { name: 'Turn time limit' })
      .closest('tr')!;
    expect(within(timeout).getByText('2 h')).toBeInTheDocument();
    expect(within(timeout).getByText('set for all servers')).toBeInTheDocument();
    const sessions = within(panel)
      .getByRole('rowheader', { name: 'Terminals per server' })
      .closest('tr')!;
    expect(within(sessions).getByText('deployment default')).toBeInTheDocument();

    const input = within(panel).getByLabelText('Terminals per server for runner-a');
    fireEvent.change(input, { target: { value: '8' } });
    fireEvent.submit(input.closest('form')!);

    await waitFor(() =>
      expect(mocked.serverSettings).toHaveBeenCalledWith('runner-a', {
        terminal_max_sessions: 8,
      }),
    );
    expect(
      await within(sessions).findByText('set for this server · applying 8'),
    ).toBeInTheDocument();
  });

  it('sets fractional container CPU for one server and resets it to the global value', async () => {
    const cpuDefinition = {
      key: 'sandbox_cpu_millicores',
      env: 'AGENT_SANDBOX_CPU_MILLICORES',
      label: 'Container CPU',
      description: 'CPU limit for new sandboxes. Existing sandboxes keep their limit.',
      unit: 'millicores',
      default: 2000,
      minimum: 100,
      maximum: 256000,
      scope: 'runner',
    } as const;
    const resourcePool = (settings: Record<string, number>) => ({
      ...settingsPool([
        settingsHost({
          settings_desired: settings,
          settings_applied: { sandbox_cpu_millicores: 2000 },
        }),
      ]),
      host_settings: { sandbox_cpu_millicores: 4000 },
      host_setting_definitions: [cpuDefinition],
    });
    mocked.list.mockResolvedValue(resourcePool({}));
    mocked.serverSettings.mockResolvedValueOnce(resourcePool({ sandbox_cpu_millicores: 1250 }));
    mocked.serverSettings.mockResolvedValueOnce(resourcePool({}));
    renderPage();
    await openPanel();

    const panel = screen.getByRole('region', { name: 'Sandbox settings for runner-a' });
    const input = within(panel).getByLabelText('Container CPU for runner-a');
    expect(input).toHaveAttribute('placeholder', '4');
    expect(within(panel).getByLabelText(/^Container CPU .* unit$/)).toHaveTextContent(/^vCPU$/);
    expect(within(panel).getByText('2 vCPU')).toBeInTheDocument();
    fireEvent.change(input, { target: { value: '1.25' } });
    fireEvent.submit(input.closest('form')!);

    await waitFor(() =>
      expect(mocked.serverSettings).toHaveBeenCalledWith('runner-a', {
        sandbox_cpu_millicores: 1250,
      }),
    );
    expect(
      await within(panel).findByText('set for this server · applying 1.25 vCPU'),
    ).toBeInTheDocument();
    fireEvent.click(within(panel).getByRole('button', { name: 'Use default' }));
    await waitFor(() =>
      expect(mocked.serverSettings).toHaveBeenCalledWith('runner-a', {
        sandbox_cpu_millicores: null,
      }),
    );
    expect(
      await within(panel).findByText('set for all servers · applying 4 vCPU'),
    ).toBeInTheDocument();
    expect(within(panel).getByLabelText('Container CPU for runner-a')).toHaveAttribute(
      'placeholder',
      '4',
    );
  });

  it('offers the deployment default after reset even when the host reports an old environment value', async () => {
    mocked.list.mockResolvedValue(
      settingsPool([settingsHost({ settings_local: { agent_timeout_s: 999 } })]),
    );
    renderPage();
    await openPanel();
    const panel = screen.getByRole('region', { name: 'Sandbox settings for runner-a' });
    const input = within(panel).getByLabelText('Turn time limit for runner-a');
    expect(input).toHaveAttribute('placeholder', '1');
    expect(within(panel).getByLabelText(/^Turn time limit .* unit$/)).toHaveTextContent(/^h$/);
    const timeout = within(panel)
      .getByRole('rowheader', { name: 'Turn time limit' })
      .closest('tr')!;
    expect(within(timeout).getByText('deployment default')).toBeInTheDocument();
    expect(within(timeout).queryByText(/applying/)).not.toBeInTheDocument();
  });
});
