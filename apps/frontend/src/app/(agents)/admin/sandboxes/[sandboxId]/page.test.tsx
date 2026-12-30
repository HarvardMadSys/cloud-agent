// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import {
  deleteAdminSandbox,
  getAdminSandbox,
  getAdminSandboxHistory,
  type AdminSandbox,
  type AdminSandboxDetail,
  type AdminSandboxHistory,
  type AdminSandboxHistoryEvent,
  type AdminSandboxMember,
} from '@/lib/api/adminSandboxes';
import { APIError } from '@/lib/utils/errors';
import {
  adminSandbox,
  adminSandboxDetail,
  adminSandboxUsage as usage,
  SANDBOX_OBSERVED_AT as observedAt,
} from '@/test/adminSandboxes';
import { setBrowserNumberLocale } from '@/test/browserNumberLocale';
import { getComputeServers } from '@/lib/api/compute';
import { serverHost, serversNamed } from '@/test/compute';
import { deferred } from '@/test/deferred';
import { setPageHidden } from '@/test/pageVisibility';
import { fakePollTimers } from '@/test/pollTimers';
import { inTimeZone } from '@/test/timeZone';

import { ADMIN_UNANSWERED_CHANGE_MS } from '../../adminKept';
import { changeUnderWay } from '../../changeUnderWay';
import { sandboxInventory } from '../../reads/sandboxes';
import { dateTime } from '@/components/features/admin/dates';
import AdminSandboxPage from './page';

vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: async () => ({
    pages: [],
    documents: {},
    setup: { required: false, groups: [], bootstrap_missing: [] },
  }),
}));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({
    state: {
      user: {
        id: 'admin-one',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    },
  }),
}));
vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-1',
}));
vi.mock('next/navigation', async (importOriginal) => ({
  ...(await importOriginal<typeof import('next/navigation')>()),
  useParams: () => ({ sandboxId: 'sandbox/one' }),
  useSearchParams: () => new URLSearchParams(window.location.search),
}));
vi.mock('@/lib/api/adminSandboxes', () => ({
  archiveAdminSandbox: vi.fn(),
  deleteAdminSandbox: vi.fn(),
  getAdminSandbox: vi.fn(),
  getAdminSandboxes: vi.fn(),
  getAdminSandboxHistory: vi.fn(),
  restoreAdminSandbox: vi.fn(),
  restoreAdminSandboxCheckpoint: vi.fn(),
  stopAdminSandbox: vi.fn(),
}));

const DELETED = {
  state: 'lost',
  container_id: null,
  deletion_state: 'deleted',
  deletion_requested_at: '2026-10-10T10:01:00Z',
  deletion_archive_key: 's3://sandbox-archives/sandbox-one.tar.gz',
  deletion_sha256: 'a'.repeat(64),
  deletion_size_bytes: 12_345,
  deleted_at: '2026-10-10T10:02:00Z',
} satisfies Partial<AdminSandbox>;

const sandbox = (overrides: Partial<AdminSandbox> = {}) =>
  adminSandbox('sandbox/one', { title: 'Fix login', state: 'stopped', ...overrides });

function event(
  id: number,
  eventType: string,
  createdAt: string,
  overrides: Partial<AdminSandboxHistoryEvent> = {},
): AdminSandboxHistoryEvent {
  return {
    id,
    generation: 4,
    event_type: eventType,
    from_state: null,
    to_state: null,
    source: 'system',
    actor_id: null,
    created_at: createdAt,
    details: {},
    ...overrides,
  };
}

const MEMBER: AdminSandboxMember = {
  thread_id: 'thread/one',
  title: 'Main task',
  user_id: 'owner-one',
  resident_slot_id: 0,
  resident_state: 'stopped',
  context_status: 'restored',
  native_state: 'ready',
  active_attempt_id: null,
  last_settled_job_id: 'job-one',
  created_at: '2026-10-10T09:00:00Z',
  updated_at: observedAt,
};
const CHECKPOINT: NonNullable<AdminSandboxHistory['latest_checkpoint']> = {
  id: 'c'.repeat(32),
  generation: 1,
  host: 'runner-one',
  size_bytes: 12 * 1024 * 1024,
  new_layer_bytes: 12 * 1024 * 1024,
  state: 'reported',
  captured_at: '2026-10-10T09:05:00Z',
  recorded_at: '2026-10-10T09:05:10Z',
  durations_ms: {},
};

function history(overrides: Partial<AdminSandboxHistory> = {}): AdminSandboxHistory {
  return {
    sandbox: sandbox(),
    members: [MEMBER],
    member_history_count: 1,
    member_history_truncated: false,
    latest_checkpoint: null,
    events: [
      event(2, 'sandbox.stopped', '2026-10-10T09:02:00Z', {
        from_state: 'running',
        to_state: 'stopped',
        source: 'host',
      }),
      event(1, 'sandbox.created', '2026-10-10T09:00:00Z', {
        to_state: 'provisioning',
        source: 'admin',
        actor_id: 'admin:owner-two',
        details: { image_digest: 'sha256:abc' },
      }),
    ],
    observed_at: observedAt,
    next_cursor: null,
    ...overrides,
  };
}

/** Both reads of the page answer with this sandbox. */
function serve(
  fields: Partial<AdminSandbox>,
  { detail, ...more }: Partial<AdminSandboxHistory> & { detail?: Partial<AdminSandboxDetail> } = {},
) {
  const row = sandbox(fields);
  vi.mocked(getAdminSandboxHistory).mockResolvedValue(history({ sandbox: row, ...more }));
  vi.mocked(getAdminSandbox).mockResolvedValue({
    ...adminSandboxDetail(row.id),
    sandbox: row,
    members: [MEMBER],
    ...detail,
  });
}

/** The page's second read, of the readings, fails: the history has to do alone. */
const withoutReadings = () =>
  vi.mocked(getAdminSandbox).mockRejectedValue(new Error('No readings'));

async function open() {
  const view = render(<AdminSandboxPage />);
  await screen.findByRole('region', { name: 'History' });
  await act(async () => {});
  return view;
}
const fact = (label: string) => screen.getByText(label, { selector: 'dt' }).nextElementSibling!;
const events = () =>
  within(within(screen.getByRole('region', { name: 'History' })).getByRole('table'))
    .getAllByRole('rowheader')
    .map((header) => within(header).getByRole('button').textContent);

/** What the menu of the page offers. It is closed again. */
function menuItems(): (string | null)[] {
  fireEvent.click(screen.getByRole('button', { name: 'More actions' }));
  const items = screen.getAllByRole('menuitem').map((item) => item.textContent);
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
  return items;
}
async function choose(item: string) {
  fireEvent.click(screen.getByRole('button', { name: 'More actions' }));
  fireEvent.click(screen.getByRole('menuitem', { name: item }));
  await waitFor(() => expect(document.querySelector('button[data-confirm]')).not.toBeNull());
}
const yes = () => fireEvent.click(document.querySelector('button[data-confirm]')!);

beforeEach(() => {
  vi.resetAllMocks();
  window.history.replaceState(null, '', '/admin/sandboxes/sandbox%2Fone');
  serve({});
  vi.mocked(deleteAdminSandbox).mockResolvedValue({
    ...adminSandboxDetail('sandbox/one'),
    sandbox: sandbox({ deletion_state: 'pending' }),
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

// The page says local times, with the zone named; these tests view it from New York.
inTimeZone('America/New_York');

/** The note that the sandbox is deleted, and when. */
function deletedNote(_: string, element: Element | null): boolean {
  return (
    element?.getAttribute('role') === 'status' &&
    /^Sandbox deleted\b.* Deleted 10 Oct 2026, 06:02\.$/.test(element.textContent ?? '')
  );
}

describe('the page of a sandbox', () => {
  it('says what it is, in local time and in UTC with no hover needed', async () => {
    serve(
      { execution_profile: 'untrusted-kata-v1', idle_deadline: '2026-10-10T11:00:00Z' },
      { latest_checkpoint: CHECKPOINT, member_history_count: 5 },
    );
    await open();
    expect(screen.getByRole('heading', { name: 'Fix login', level: 1 })).toBeInTheDocument();
    expect(fact('Agent')).toHaveTextContent('Codex 1.2.3');
    expect(fact('Tasks')).toHaveTextContent('2 of 8, 5 over time');
    expect(within(fact('First task') as HTMLElement).getByRole('link')).toHaveAttribute(
      'href',
      expect.stringMatching(/thread-sandbox%2Fone$/),
    );
    expect(fact('Isolation')).toHaveTextContent('Virtual machine (Kata)');
    expect(fact('Created')).toHaveTextContent('10 Oct 2026, 05:00');
    expect(fact('Created')).toHaveTextContent('10 Oct 2026, 09:00 UTC');
    expect(fact('Last active')).toHaveTextContent('10 Oct 2026, 05:59');
    expect(fact('Stops when idle')).toHaveTextContent('10 Oct 2026, 07:00');
    expect(fact('Checkpoint')).toHaveTextContent('12 MiB');
    expect(fact('Checkpoint')).toHaveTextContent('10 Oct 2026, 05:05');
    cleanup();
    serve({});
    await open();
    await waitFor(() => expect(fact('Checkpoint')).toHaveTextContent('None'));
    expect(fact('Stops when idle')).toHaveTextContent('No time set');
  });

  describe('before it is read', () => {
    /** The list of a state, read so many minutes ago, with the sandbox as it was then. */
    const listed = (state: 'running' | 'all', minutesAgo: number, row: Partial<AdminSandbox>) => {
      const at = performance.now() - minutesAgo * 60_000;
      const sandboxes = [{ sandbox: sandbox(row), observedAtMs: at }];
      sandboxInventory.keep('admin-1', { sandboxes, observedAt, appliedAtMs: at }, state, false);
    };
    let answer: () => Promise<void>;
    let fail: () => Promise<void>;
    beforeEach(() => {
      const readings = deferred<AdminSandboxDetail>();
      const past = deferred<AdminSandboxHistory>();
      vi.mocked(getAdminSandbox).mockReturnValue(readings.promise);
      vi.mocked(getAdminSandboxHistory).mockReturnValue(past.promise);
      answer = () =>
        act(async () => {
          readings.resolve({ ...adminSandboxDetail('sandbox/one'), sandbox: sandbox() });
          past.resolve(history());
        });
      fail = () =>
        act(async () => {
          readings.reject(new Error('Sandbox not found'));
          past.reject(new Error('Sandbox not found'));
        });
    });
    afterEach(() => sandboxInventory.empty());

    const head = () => screen.getByRole('heading', { level: 1 }).closest('header')!;
    const buttons = () =>
      within(head())
        .getAllByRole('button')
        .map((button) => button.getAttribute('aria-label') ?? button.textContent);
    const outlines = () => head().querySelectorAll('[aria-hidden] > .ui-bone').length;

    it('has the parts of its head together with its name', async () => {
      render(<AdminSandboxPage />);
      expect(screen.getByRole('heading', { name: 'Sandbox', level: 1 })).toBeInTheDocument();
      expect(outlines()).toBe(1);
      expect(head()).not.toHaveTextContent('sandbox/one');
      expect(within(head()).queryByRole('button')).toBeNull();
      await answer();
      expect(screen.getByRole('heading', { name: 'Fix login', level: 1 })).toBeInTheDocument();
      expect(outlines()).toBe(0);
      expect(head()).toHaveTextContent('sandbox/one');
      expect(buttons()).toEqual(['Copy sandbox ID', 'Refresh', 'More actions']);
    });

    it('is called as the newest list calls it, and its state and actions wait', async () => {
      listed('running', 10, { title: 'Old name', state: 'running', host_last_heartbeat_at: null });
      listed('all', 0, { title: 'Fix login', state: 'running' });
      render(<AdminSandboxPage />);
      expect(screen.getByRole('heading', { name: 'Fix login', level: 1 })).toBeInTheDocument();
      expect(head()).toHaveTextContent('sandbox/one');
      expect(outlines()).toBe(1);
      expect(head()).not.toHaveTextContent(/Idle|Running|Server/);
      for (const name of ['Stop', 'More actions'])
        expect(screen.getByRole('button', { name })).toBeDisabled();
      await answer();
      expect(head()).toHaveTextContent('Stopped');
      expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
      expect(screen.getByRole('button', { name: 'More actions' })).toBeEnabled();
    });

    it('keeps no place for Stop where the newest list had it as stopped', () => {
      listed('all', 0, { state: 'stopped' });
      listed('running', 10, { state: 'running' });
      render(<AdminSandboxPage />);
      expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
    });

    it('has nothing of a list any more once it cannot be read', async () => {
      listed('running', 0, { state: 'running' });
      render(<AdminSandboxPage />);
      await fail();
      const unread = () => {
        expect(screen.getByRole('heading', { name: 'Sandbox', level: 1 })).toBeInTheDocument();
        expect(head()).toHaveTextContent('sandbox/one');
        expect(outlines()).toBe(0);
        expect(buttons()).toEqual(['Copy sandbox ID', 'Refresh']);
      };
      unread();
      const again = deferred<AdminSandboxDetail>();
      vi.mocked(getAdminSandbox).mockReturnValue(again.promise);
      vi.mocked(getAdminSandboxHistory).mockReturnValue(deferred<AdminSandboxHistory>().promise);
      await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Refresh' })));
      unread();
      await act(async () =>
        again.resolve({ ...adminSandboxDetail('sandbox/one'), sandbox: sandbox() }),
      );
      expect(screen.getByRole('heading', { name: 'Fix login', level: 1 })).toBeInTheDocument();
    });
  });

  it('names a server that was added by hand by what its machine reported', async () => {
    vi.mocked(getComputeServers).mockResolvedValue({
      ...serversNamed({}),
      hosts: [serverHost('host-one', 'online', { physical_host: 'box' })],
    });
    onTestFinished(() => void vi.mocked(getComputeServers).mockReset());
    serve({ host: 'host-one' });
    await open();
    expect(screen.getByRole('link', { name: 'box' })).toHaveAttribute(
      'href',
      '/admin/servers/host-one',
    );
  });

  it('says its ID once where its first task has no title', async () => {
    serve({ title: null });
    await open();
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(/^Untitled$/);
    expect(screen.getAllByText('sandbox/one', { exact: true })).toHaveLength(1);
    expect(fact('First task')).toHaveTextContent('Untitled thread-sandbox/one');
  });

  it('shows what it uses of its limits, with every reading behind a fold', async () => {
    serve({
      state: 'running',
      created_at: '2026-10-08T06:56:00Z',
      disk_limit_mib: 20_480,
      terminal_count: 0,
      terminal_count_observed_at: '2026-10-10T09:57:00Z',
      resource_usage: usage({ cpu_cores: 1, memory_bytes: 1024 ** 3, pids: null }),
    });
    await open();
    const now = screen.getByRole('region', { name: 'Now' });
    expect(now).toHaveTextContent('50 %1.00 of 2 cores');
    expect(now).toHaveTextContent('25 %1 GiB of 4 GiB');
    expect(now).toHaveTextContent('Use not measured, 20 GiB limit');
    expect(now).toHaveTextContent(/Read \d+s ago/);
    fireEvent.click(screen.getByText('More readings'));
    expect(fact('Network received')).toHaveTextContent('2 KiB, 2 B/s');
    expect(fact('Disk written')).toHaveTextContent('1 KiB, 1 B/s');
    // What was not measured is not zero.
    expect(fact('Processes')).toHaveTextContent('Unavailable');
    expect(fact('Terminals')).toHaveTextContent('0, 3m ago');
    expect(fact('CPU measured over')).toHaveTextContent('30 s');
    expect(fact('Sampled')).toHaveTextContent('10 Oct 2026, 05:59:55');
    expect(fact('Limits set')).toHaveTextContent('2 cores, 4 GiB memory, 20 GiB disk');
    expect(fact('Sandbox’s age')).toHaveTextContent(/^2d 3h 4m \ds$/);
    expect(fact('Container ID')).toHaveTextContent('container-sandbox/one');
  });

  it('leads with a server that has gone silent, and how old the checkpoint is', async () => {
    serve(
      { state: 'running', host_last_heartbeat_at: '2026-10-10T09:18:00Z' },
      { latest_checkpoint: { ...CHECKPOINT, captured_at: '2026-10-10T06:30:00Z' } },
    );
    await open();
    // The state is the last one known, which the server has not confirmed since 5:18 in New York.
    const states = screen.getByText('Idle').parentElement!;
    expect(states).toHaveTextContent(/^IdleServer silent since (.+, )?05:18$/);
    expect(
      screen.getByText(
        'host-one has not answered for 42 minutes. The last checkpoint is 3 hours old.',
      ),
    ).toBeInTheDocument();
  });

  it('says the silence beside a sandbox that has stopped too, and beside its checkpoint alone', async () => {
    serve({ state: 'stopped', host_last_heartbeat_at: null });
    await open();
    expect(screen.getByText('Server has never answered').parentElement).toHaveTextContent(
      'StoppedServer has never answered',
    );
    expect(screen.getByText(/^host-one has never answered\./)).toBeInTheDocument();
    cleanup();
    // No server holds this one, so there is nothing to warn of.
    serve({ state: 'cold', host_last_heartbeat_at: null });
    await open();
    expect(screen.getByText('Checkpoint only').parentElement).toHaveTextContent('Server has never');
    expect(screen.queryByText(/^host-one has never answered\./)).not.toBeInTheDocument();
    cleanup();
    serve({ state: 'stopped' });
    await open();
    expect(screen.queryByText(/^Server (silent|has)/)).not.toBeInTheDocument();
  });

  it('is read again every 30 seconds, for its state and readings', async () => {
    fakePollTimers();
    serve({ state: 'running' });
    await open();
    expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument();
    vi.mocked(getAdminSandbox).mockResolvedValue({
      ...adminSandboxDetail('sandbox/one'),
      sandbox: sandbox({ state: 'running', active_attempt_count: 1, resource_usage: usage() }),
      members: [{ ...MEMBER, active_attempt_id: 7, resident_state: 'live' }],
      observed_at: '2026-10-10T10:00:30Z',
    });
    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    expect(getAdminSandbox).toHaveBeenCalledTimes(2);
    expect(getAdminSandboxHistory).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument();
    const tasks = screen.getByRole('region', { name: 'Tasks' });
    expect(tasks).toHaveTextContent('Main taskRunning a turn');
    expect(screen.getByRole('region', { name: 'Now' })).toHaveTextContent('0.25 of 2 cores');
  });

  it('waits for readings that take longer than 30 seconds, and shows them', async () => {
    fakePollTimers();
    serve({ state: 'running' });
    await open();
    vi.mocked(getAdminSandbox).mockImplementation(async () => {
      await new Promise((resolve) => setTimeout(resolve, 40_000));
      return {
        ...adminSandboxDetail('sandbox/one'),
        sandbox: sandbox({ state: 'running', resource_usage: usage() }),
        observed_at: '2026-10-10T10:00:30Z',
      };
    });
    // The page draws only between two steps.
    const later = async (seconds: number) => {
      for (let left = seconds; left > 0; left -= 5)
        await act(async () => vi.advanceTimersByTimeAsync(5_000));
    };
    await later(65);
    expect(getAdminSandbox).toHaveBeenCalledTimes(2);
    await later(10);
    expect(screen.getByRole('region', { name: 'Now' })).toHaveTextContent('0.25 of 2 cores');
  });

  it('says that readings which fail to be read again are the previous ones', async () => {
    fakePollTimers();
    serve({ state: 'running' });
    await open();
    vi.mocked(getAdminSandbox).mockRejectedValue(new Error('Not reachable'));
    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    expect(
      screen.getByText('Not reachable. The readings below are from the previous read.'),
    ).toBeInTheDocument();
  });

  it('keeps its history and facts when only the readings cannot be read', async () => {
    serve({ state: 'running' });
    vi.mocked(getAdminSandbox).mockRejectedValue(new APIError('SERVER_ERROR', 'boom', 500));
    await open();
    expect(await screen.findByText(/Server error/)).toBeInTheDocument();
    expect(events()).toHaveLength(2);
    expect(screen.getByRole('region', { name: 'Now' })).toHaveTextContent('No reading');
  });

  it('lists the tasks that were in it, in the console’s words, and says when some are left out', async () => {
    serve({}, { member_history_count: 300, member_history_truncated: true });
    await open();
    expect(getAdminSandboxHistory).toHaveBeenCalledWith(
      'sandbox/one',
      { limit: 200 },
      expect.any(AbortSignal),
    );
    const tasks = screen.getByRole('region', { name: 'Tasks' });
    expect(within(tasks).getByRole('link', { name: 'Main task' })).toHaveAttribute(
      'href',
      '/admin/sessions/thread%2Fone',
    );
    expect(within(tasks).getByRole('status')).toHaveTextContent('Showing 1 of 300 tasks.');
    const cells = within(tasks).getAllByRole('cell');
    expect(cells.map((cell) => cell.textContent)).toEqual([
      'owner-one',
      'No',
      'Restored',
      'Can be resumed',
    ]);
  });

  it.each<[string, Partial<AdminSandbox>, RegExp]>([
    ['a stop that waits', { state: 'stopping', stop_requested_at: observedAt }, /Stop requested\./],
    ['a stop nobody asked for', { state: 'stopping' }, /The container is stopping\./],
    ['a checkpoint only', { state: 'cold' }, /restores it from its latest checkpoint/],
    ['failed restores', { state: 'cold', restore_failures: 2 }, /2 restores from its checkpoint/],
    [
      'a lost one that can come back',
      { state: 'lost', container_id: null, restorable: true },
      /reported its checkpoint as missing or damaged/,
    ],
    ['one being restored', { state: 'restoring' }, /is making this sandbox again/],
    ['one removed from the list', { archived_at: observedAt }, /^Removed from the list\.$/],
  ])('says what follows from %s', async (_, fields, note) => {
    serve(fields);
    await open();
    expect(screen.getAllByText(note).length).toBeGreaterThan(0);
  });
});

describe('its history', () => {
  it('is newest first, and a row opens everything recorded with it', async () => {
    await open();
    expect(events()).toEqual(['Sandbox stopped', 'Sandbox created']);
    const table = within(screen.getByRole('region', { name: 'History' })).getByRole('table');
    expect(table).toHaveTextContent('running → stopped');
    expect(table).not.toHaveTextContent('unknown');
    fireEvent.click(screen.getByRole('button', { name: 'Sandbox created' }));
    const drawer = await screen.findByRole('dialog', { name: 'Sandbox created' });
    expect(window.location.search).toBe('?event=1');
    for (const [label, value] of [
      ['When', '10 Oct 2026, 05:00:00'],
      ['When', '10 Oct 2026, 09:00:00 UTC'],
      ['State', 'provisioning'],
      ['Source', 'admin'],
      ['Actor', 'admin:owner-two'],
      ['Generation', '4'],
      ['Event', '#1, sandbox.created'],
      ['Image digest', 'sha256:abc'],
    ])
      expect(
        within(drawer).getByText(label, { selector: 'dt' }).nextElementSibling,
      ).toHaveTextContent(value);
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    await waitFor(() => expect(window.location.search).toBe(''));
  });

  it('says in the console’s words what a deletion and the list did', async () => {
    const step = (id: number, type: string, from_state: string | null, to_state: string | null) =>
      event(id, type, `2026-10-10T09:0${id}:00Z`, { from_state, to_state });
    serve(DELETED, {
      events: [
        step(8, 'inventory_visibility_changed', 'visible', 'archived'),
        step(7, 'state_changed', 'stopped', 'lost'),
        step(6, 'deletion_state_changed', 'pending', 'deleted'),
        // One step of the control plane, at one moment.
        { ...step(5, 'state_changed', 'stopped', 'lost'), created_at: '2026-10-10T09:06:00Z' },
        step(4, 'deletion_state_changed', 'none', 'pending'),
        step(3, 'admin_delete_requested', null, null),
        step(2, 'state_changed', 'running', 'stopped'),
        step(1, 'some_new_event', 'cold', 'running'),
      ],
    });
    await open();
    const rows = within(
      within(screen.getByRole('region', { name: 'History' })).getByRole('table'),
    ).getAllByRole('row');
    const said = rows.slice(1).map((row) => row.textContent);
    expect(events()).toEqual([
      'List entry changed',
      'State changed',
      'Deletion changed',
      'State changed',
      'Deletion changed',
      'Deletion requested',
      'State changed',
      'Some new event',
    ]);
    expect(said[0]).toContain('on the list → removed');
    // Lost after the deletion was over is not of its making.
    expect(said[1]).toContain('stopped → lost');
    expect(said[2]).toContain('pending → deleted');
    expect(said[3]).toContain('stopped → container removed');
    expect(said[4]).toContain('not requested → pending');
    expect(said[7]).toContain('checkpoint only → running');
    fireEvent.click(screen.getByRole('button', { name: 'List entry changed' }));
    expect(await screen.findByRole('dialog')).toHaveTextContent('#8, inventory_visibility_changed');
  });

  it('tells each change of a deletion once, and still opens the record that repeats it', async () => {
    const at = (minute: number) => `2026-10-10T09:0${minute}:00Z`;
    const step = (id: number, type: string, minute: number, from_state: string, to_state: string) =>
      event(id, type, at(minute), { from_state, to_state });
    serve(DELETED, {
      events: [
        step(8, 'deletion_state_changed', 5, 'pending', 'deleted'),
        step(7, 'inventory_visibility_changed', 5, 'visible', 'archived'),
        step(6, 'state_changed', 5, 'stopped', 'lost'),
        step(5, 'deletion_completed', 5, 'pending', 'deleted'),
        step(4, 'deletion_state_changed', 3, 'none', 'pending'),
        step(3, 'admin_delete_requested', 3, 'none', 'pending'),
        // A change that nothing else tells.
        step(2, 'state_changed', 2, 'running', 'stopped'),
      ],
    });
    window.history.replaceState(null, '', `${window.location.pathname}?event=8`);
    await open();
    expect(await screen.findByRole('dialog')).toHaveTextContent('#8, deletion_state_changed');
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(events()).toEqual([
      'List entry changed',
      'State changed',
      'Deletion completed',
      'Deletion requested',
      'State changed',
    ]);
  });

  it.each([
    ['stopped', 'stopped → container removed'],
    ['cold', 'checkpoint only → deleted'],
  ])(
    'says how a deleted sandbox went that was %s, with no event from before',
    async (from, went) => {
      const at = '2026-10-10T09:06:00Z';
      serve(DELETED, {
        events: [
          event(6, 'deletion_state_changed', at, { from_state: 'archived', to_state: 'deleted' }),
          event(5, 'state_changed', at, { from_state: from, to_state: 'lost' }),
        ],
        next_cursor: 'older',
      });
      await open();
      const [, , lost] = within(
        within(screen.getByRole('region', { name: 'History' })).getByRole('table'),
      ).getAllByRole('row');
      expect(lost).toHaveTextContent(went);
      fireEvent.click(within(lost).getByRole('button', { name: 'State changed' }));
      expect(await screen.findByRole('dialog')).toHaveTextContent(went);
    },
  );

  it('is found by its old address, and links to the audit log of the sandbox', async () => {
    await open();
    const section = screen.getByRole('region', { name: 'History' });
    expect(document.getElementById('sandbox-history-heading')).toHaveTextContent('History');
    expect(document.getElementById('sandbox-trajectory-heading')).toBe(section);
    expect(within(section).getByRole('link', { name: 'Audit log' })).toHaveAttribute(
      'href',
      '/admin/audit?target_type=sandbox&target_id=sandbox%2Fone',
    );
  });

  it('leaves the way to the audit log when it could not be read', async () => {
    vi.mocked(getAdminSandboxHistory).mockRejectedValue(new Error('Out of reach'));
    await open();
    const section = screen.getByRole('region', { name: 'History' });
    expect(section).toHaveTextContent('It could not be read.');
    expect(within(section).getByRole('link', { name: 'Audit log' })).toHaveAttribute(
      'href',
      '/admin/audit?target_type=sandbox&target_id=sandbox%2Fone',
    );
  });

  it('loads and merges another page without repeating an event', async () => {
    vi.mocked(getAdminSandboxHistory)
      .mockResolvedValueOnce(history({ next_cursor: 'next+page' }))
      .mockResolvedValueOnce(
        history({
          events: [
            event(1, 'sandbox.created', '2026-10-10T09:00:00Z'),
            event(3, 'sandbox.started', '2026-10-10T09:01:00Z'),
          ],
        }),
      );
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Show more events' }));
    await waitFor(() => expect(events()).toHaveLength(3));
    expect(getAdminSandboxHistory).toHaveBeenLastCalledWith(
      'sandbox/one',
      { limit: 200, cursor: 'next+page' },
      expect.any(AbortSignal),
    );
    expect(events()).toEqual(['Sandbox stopped', 'Sandbox started', 'Sandbox created']);
    expect(screen.queryByRole('button', { name: 'Show more events' })).not.toBeInTheDocument();
  });

  it('does not let stale pagination overwrite a newer deletion tombstone', async () => {
    withoutReadings();
    fakePollTimers();
    let resolveOlder!: (value: AdminSandboxHistory) => void;
    const olderPage = new Promise<AdminSandboxHistory>((resolve) => {
      resolveOlder = resolve;
    });
    const pending = history({
      sandbox: sandbox({
        deletion_state: 'pending',
        deletion_requested_at: '2026-10-10T10:01:00Z',
      }),
      next_cursor: 'older-events',
    });
    vi.mocked(getAdminSandboxHistory)
      .mockResolvedValueOnce(pending)
      .mockReturnValueOnce(olderPage)
      .mockResolvedValueOnce(
        history({
          sandbox: sandbox({
            state: 'lost',
            container_id: null,
            deletion_state: 'deleted',
            deletion_requested_at: '2026-10-10T10:01:00Z',
            deletion_archive_key: 's3://sandbox-archives/sandbox-one.tar.gz',
            deleted_at: '2026-10-10T10:02:00Z',
          }),
          events: [
            event(3, 'deleted', '2026-10-10T10:02:00Z', {
              from_state: 'stopped',
              to_state: 'deleted',
              source: 'host',
            }),
          ],
        }),
      );
    render(<AdminSandboxPage />);

    fireEvent.click(await screen.findByRole('button', { name: 'Show more events' }));
    await waitFor(() => expect(getAdminSandboxHistory).toHaveBeenCalledTimes(2));
    await act(async () => vi.advanceTimersByTimeAsync(3_000));
    expect(await screen.findByText(deletedNote)).toBeInTheDocument();

    await act(async () => {
      resolveOlder(
        history({
          sandbox: pending.sandbox,
          events: [event(1, 'sandbox.created', '2026-10-10T09:00:00Z')],
          next_cursor: null,
          observed_at: '2026-10-10T10:01:30Z',
        }),
      );
      await olderPage;
    });

    expect(screen.getByText(deletedNote)).toBeInTheDocument();
    expect(screen.queryByText(/Archiving to S3/)).not.toBeInTheDocument();
    expect(menuItems()).toEqual(['Remove from the list']);
  });
});

describe('its deletion', () => {
  it('sends what was asked about, though the page was read again, and follows it to the end', async () => {
    fakePollTimers();
    await open();
    await choose('Archive and delete');
    // While the question is open, the page reads that the sandbox has another container.
    vi.mocked(getAdminSandbox).mockResolvedValue({
      ...adminSandboxDetail('sandbox/one'),
      sandbox: sandbox({ generation: 9, container_id: 'newer' }),
      observed_at: '2026-10-10T10:00:30Z',
    });
    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    vi.mocked(getAdminSandboxHistory).mockResolvedValue(
      history({ sandbox: sandbox({ deletion_state: 'pending' }) }),
    );
    yes();
    await act(async () => {});
    expect(deleteAdminSandbox).toHaveBeenCalledOnce();
    expect(deleteAdminSandbox).toHaveBeenCalledWith(
      'sandbox/one',
      {
        generation: 4,
        container_id: 'container-sandbox/one',
        last_activity_at: '2026-10-10T09:59:00Z',
      },
      expect.any(AbortSignal),
      false,
      false,
    );
  });

  it('is followed while it runs, and leaves the receipt of its archive', async () => {
    fakePollTimers();
    serve({ deletion_state: 'pending', deletion_requested_at: observedAt });
    await open();
    expect(screen.getByText(/Archiving to S3\./)).toHaveTextContent(
      'The container is deleted once the upload is verified.',
    );
    serve(DELETED, { observed_at: '2026-10-10T10:02:10Z' });
    await act(async () => vi.advanceTimersByTimeAsync(3_000));
    const note = screen.getByText(deletedNote);
    expect(note).toHaveTextContent('archived in S3');
    expect(within(note).getByText(/^10 Oct 2026, 06:02$/)).toHaveAttribute(
      'title',
      expect.stringMatching(/\n10 Oct 2026, 10:02:00 UTC$/),
    );
    expect(menuItems()).toEqual(['Remove from the list']);
  });

  it('shows the receipt as text and in English, whatever the browser speaks', async () => {
    setBrowserNumberLocale('de-DE');
    const archive = 'javascript:alert(document.cookie)';
    serve({ ...DELETED, deletion_archive_key: archive });
    await open();
    expect(screen.getByText(archive)).toHaveProperty('tagName', 'CODE');
    expect(screen.getByText(/Archive size: 12,345 bytes/)).toBeInTheDocument();
    expect(screen.getByText(/^SHA-256:/)).toHaveTextContent(`SHA-256: ${DELETED.deletion_sha256}`);
    for (const link of screen.getAllByRole('link'))
      expect(link).not.toHaveAttribute('href', archive);
  });

  it('waits for the attempts of a deletion, which stand over the history', async () => {
    const readings = deferred<AdminSandboxDetail>();
    serve({ deletion_state: 'failed', deletion_error: 'S3 upload failed.' });
    vi.mocked(getAdminSandbox).mockReturnValue(readings.promise);
    render(<AdminSandboxPage />);
    await screen.findByRole('heading', { name: 'Fix login' });
    expect(screen.queryByRole('region', { name: 'History' })).not.toBeInTheDocument();
    await act(async () =>
      readings.resolve({
        ...adminSandboxDetail('sandbox/one'),
        sandbox: sandbox({ deletion_state: 'failed' }),
      }),
    );
    expect(screen.getByRole('region', { name: 'History' })).toBeInTheDocument();
  });

  it('claims no archive for a sandbox deleted without one', async () => {
    serve({ ...DELETED, deletion_archive_key: null, deletion_discard: true });
    await open();
    expect(screen.getByText(/^Sandbox deleted without an S3 archive\./)).toBeInTheDocument();
    expect(screen.queryByText(/S3 archive:/)).not.toBeInTheDocument();
  });

  it('leaves no readings, and keeps what is known of the container among the facts', async () => {
    serve({ ...DELETED, container_id: 'c0ffee' });
    await open();
    expect(screen.queryByRole('region', { name: 'Now' })).not.toBeInTheDocument();
    expect(screen.queryByText('No reading')).not.toBeInTheDocument();
    expect(fact('Limits set')).toHaveTextContent('2 cores, 4 GiB memory');
    expect(fact('Container name')).toHaveTextContent('name-sandbox/one');
    expect(fact('Container ID')).toHaveTextContent('c0ffee');
  });

  it('keeps nothing of its tasks, whatever was last recorded of them', async () => {
    const task = { ...MEMBER, context_status: 'live', native_state: 'ready' };
    serve(DELETED, { members: [task], detail: { members: [task] } });
    await open();
    const tasks = screen.getByRole('region', { name: 'Tasks' });
    expect(tasks).not.toHaveTextContent(/Kept|Can be resumed|In use/);
    // Its context and its session, in the columns and in the line of a narrow screen.
    expect(within(tasks).getAllByText('Deleted')).toHaveLength(4);
  });

  it('is not read again while the page is hidden', async () => {
    fakePollTimers();
    serve({ deletion_state: 'pending', deletion_requested_at: observedAt });
    await open();
    const reads = vi.mocked(getAdminSandboxHistory).mock.calls.length;
    setPageHidden(true);
    await act(async () => vi.advanceTimersByTimeAsync(60_000));
    expect(getAdminSandboxHistory).toHaveBeenCalledTimes(reads);
    serve(DELETED, { observed_at: '2026-10-10T10:02:10Z' });
    await act(async () => setPageHidden(false));
    expect(getAdminSandboxHistory).toHaveBeenCalledTimes(reads + 1);
    // That answer says the deletion is over.
    await act(async () => vi.advanceTimersByTimeAsync(6_000));
    expect(getAdminSandboxHistory).toHaveBeenCalledTimes(reads + 1);
  });

  it('shows a verified archive while the container’s deletion waits to be tried again', async () => {
    serve({
      ...DELETED,
      state: 'stopped',
      container_id: 'c',
      deletion_state: 'archived',
      deleted_at: null,
      deletion_error: 'The server could not remove the retained container.',
    });
    await open();
    expect(screen.getByText(/Archive verified in S3/)).toHaveTextContent(
      /Waiting for the server to delete the container/,
    );
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Deletion is waiting to retry: The server could not remove the retained container.',
    );
    expect(screen.getByText(DELETED.deletion_archive_key)).toBeInTheDocument();
  });

  it.each([
    { deletion_state: 'pending' },
    { deletion_state: 'pending', deletion_discard: true },
    { deletion_state: 'archived' },
  ] as const)(
    'says that the retries of a deletion stopped, not that it goes on (%o)',
    async (deletion) => {
      serve({
        ...deletion,
        deletion_requested_at: '2026-10-10T10:01:00Z',
        deletion_retry_exhausted_at: '2026-10-10T16:01:00Z',
        deletion_error: 'S3 did not answer.',
      });
      render(<AdminSandboxPage />);

      expect(await screen.findByRole('alert')).toHaveTextContent(
        'Automatic deletion retries stopped. Resume deletion to continue the same request.',
      );
      expect(
        screen.queryByText(/Archiving to S3|Deleting|Waiting for the server/),
      ).not.toBeInTheDocument();
      expect(menuItems()).toContain('Resume deletion');
      fireEvent.click(screen.getByRole('button', { name: 'Resume deletion' }));
      expect(await screen.findByRole('dialog')).toHaveTextContent(
        /Resume the existing deletion request for sandbox sandbox\/one/,
      );
    },
  );

  it('can be asked for again once it has failed, with each attempt listed', async () => {
    const attempt: AdminSandboxDetail['deletion_attempts'][number] = {
      correlation_id: 'corr-001',
      request_id: 'request-001',
      host_id: 'host-one',
      attempt_number: 2,
      stage: 'archive_upload',
      outcome: 'retrying',
      failure_code: 'sandbox_manager_unavailable',
      sandbox_manager_status: 503,
      retry_class: 'transient',
      retry_scheduled: true,
      cleanup_outcome: 'acknowledged',
      started_at: observedAt,
      updated_at: observedAt,
      finished_at: observedAt,
    };
    serve(
      { deletion_state: 'failed', deletion_error: 'S3 upload failed.' },
      { detail: { deletion_attempts: [attempt] } },
    );
    await open();
    expect(screen.getByRole('alert')).toHaveTextContent('Deletion failed: S3 upload failed.');
    const attempts = screen.getByRole('region', { name: 'Deletion attempts' });
    expect(attempts).toHaveTextContent('Attempt 2 · retrying · archive upload');
    expect(attempts).toHaveTextContent('corr-001');
    expect(within(attempts).getByText(dateTime(observedAt))).toBeInTheDocument();
    expect(attempts).toHaveTextContent(
      'Failure: sandbox_manager_unavailable · Sandbox manager HTTP 503',
    );
    expect(attempts).toHaveTextContent(
      'Retry class: transient · Retry scheduled: yes · Cleanup: acknowledged',
    );
    await choose('Archive and delete');
    yes();
    await waitFor(() => expect(deleteAdminSandbox).toHaveBeenCalledOnce());
  });
});

describe('a page kept from the last visit', () => {
  it('reads the sandbox again behind what it shows once a change under way has ended', async () => {
    withoutReadings();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const end = changeUnderWay();
    vi.mocked(getAdminSandboxHistory).mockResolvedValueOnce(history());
    render(<AdminSandboxPage />);
    // A read waits for the change only so long.
    await act(() => vi.advanceTimersByTimeAsync(ADMIN_UNANSWERED_CHANGE_MS));
    await screen.findByText('Main task');
    const again = deferred<AdminSandboxHistory>();
    vi.mocked(getAdminSandboxHistory).mockReturnValueOnce(again.promise);
    await act(async () => end());
    expect(getAdminSandboxHistory).toHaveBeenCalledTimes(2);
    expect(screen.getByText('Main task')).toBeInTheDocument();
    await act(async () =>
      again.resolve(history({ sandbox: sandbox({ title: 'Renamed meanwhile' }) })),
    );
    expect(screen.getAllByText('Renamed meanwhile').length).toBeGreaterThan(0);
  });

  it('says that a kept sandbox is old when it cannot be read again, not when only a later page cannot', async () => {
    vi.mocked(getAdminSandboxHistory).mockResolvedValueOnce(history({ next_cursor: 'next+page' }));
    const visit = render(<AdminSandboxPage />);
    await screen.findByText('Main task');
    const out = new Error('Out of reach');
    vi.mocked(getAdminSandboxHistory).mockRejectedValueOnce(out);
    fireEvent.click(await screen.findByRole('button', { name: 'Show more events' }));
    const alert = await screen.findByText(/Out of reach/);
    expect(alert).not.toHaveTextContent('previous read');
    visit.unmount();

    vi.mocked(getAdminSandboxHistory).mockRejectedValueOnce(out);
    render(<AdminSandboxPage />);
    expect(
      await screen.findByText('Out of reach. What follows is from the previous read.'),
    ).toBeInTheDocument();
    expect(screen.getByText('Main task')).toBeInTheDocument();
  });

  it('keeps the later events it has when a read again is retried', async () => {
    const early = history({
      events: [event(1, 'created', '2026-10-10T09:00:00Z')],
      next_cursor: 'next+page',
    });
    vi.mocked(getAdminSandboxHistory).mockResolvedValueOnce(early);
    const visit = render(<AdminSandboxPage />);
    await screen.findByText('Main task');
    visit.unmount();

    vi.mocked(getAdminSandboxHistory)
      .mockRejectedValueOnce(new Error('Out of reach'))
      .mockResolvedValueOnce(
        history({ events: [event(2, 'started', '2026-10-10T09:01:00Z')], next_cursor: null }),
      )
      .mockResolvedValueOnce(early);
    render(<AdminSandboxPage />);
    await screen.findByText(/previous read/);
    fireEvent.click(screen.getByRole('button', { name: 'Show more events' }));
    expect(await screen.findByText('Started')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    await waitFor(() => expect(getAdminSandboxHistory).toHaveBeenCalledTimes(4));
    expect(screen.getByRole('button', { name: 'Created' })).toBeInTheDocument();
    expect(screen.getByText('Started')).toBeInTheDocument();
  });

  it('no longer calls a sandbox old once its deletion has been polled', async () => {
    withoutReadings();
    const pending = history({
      sandbox: sandbox({ deletion_state: 'pending', deletion_requested_at: observedAt }),
      next_cursor: 'next+page',
    });
    const out = new Error('Out of reach');
    vi.mocked(getAdminSandboxHistory).mockResolvedValueOnce(pending);
    const visit = render(<AdminSandboxPage />);
    await screen.findByText('Main task');
    visit.unmount();

    fakePollTimers();
    vi.mocked(getAdminSandboxHistory)
      .mockRejectedValueOnce(out)
      .mockResolvedValueOnce(pending)
      .mockRejectedValueOnce(out);
    render(<AdminSandboxPage />);
    await screen.findByText('Out of reach. What follows is from the previous read.');
    await act(async () => vi.advanceTimersByTimeAsync(3_000));
    expect(screen.queryByText(/Out of reach/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show more events' }));
    expect(await screen.findByText('Out of reach')).toBeInTheDocument();
  });

  describe('of a sandbox that the server no longer has', () => {
    const notFound = new APIError('NOT_FOUND', 'Sandbox not found.', 404);
    const nothingLeft = () => {
      const head = screen.getByRole('heading', { name: 'Sandbox', level: 1 }).closest('header')!;
      expect(head).not.toHaveTextContent(/Fix login|Idle/);
      const buttons = within(head).getAllByRole('button');
      expect(buttons.map((it) => it.getAttribute('aria-label') ?? it.textContent)).toEqual([
        'Copy sandbox ID',
        'Refresh',
      ]);
      expect(screen.getByText('Sandbox not found.')).toBeInTheDocument();
      expect(screen.queryByText(/previous read|Loading the sandbox/)).toBeNull();
      expect(screen.queryByText('Main task')).toBeNull();
      expect(screen.getByRole('region', { name: 'History' })).toHaveTextContent('Audit log');
    };

    it('has nothing of it, on the visits after that either', async () => {
      serve({ state: 'running' });
      const visit = await open();
      expect(screen.getByRole('button', { name: 'Stop' })).toBeEnabled();
      visit.unmount();
      vi.mocked(getAdminSandboxHistory).mockRejectedValue(notFound);
      vi.mocked(getAdminSandbox).mockRejectedValue(notFound);
      const again = render(<AdminSandboxPage />);
      expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument();
      await act(async () => {});
      nothingLeft();
      again.unmount();
      render(<AdminSandboxPage />);
      expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
      expect(screen.queryByText('Main task')).toBeNull();
      await act(async () => {});
      nothingLeft();
    });

    it('says so as soon as one read does, and until one has it again', async () => {
      fakePollTimers();
      serve({ state: 'running' });
      render(<AdminSandboxPage />);
      await act(async () => {});
      expect(screen.getByRole('button', { name: 'Stop' })).toBeEnabled();
      vi.mocked(getAdminSandbox).mockRejectedValue(notFound);
      await act(async () => vi.advanceTimersByTimeAsync(30_000));
      nothingLeft();
      const next = deferred<AdminSandboxDetail>();
      vi.mocked(getAdminSandbox).mockReturnValueOnce(next.promise);
      await act(async () => vi.advanceTimersByTimeAsync(30_000));
      nothingLeft();
      await act(async () => next.reject(new Error('Out of reach')));
      nothingLeft();
      serve({ state: 'running' });
      await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Refresh' })));
      expect(screen.getByRole('button', { name: 'Stop' })).toBeEnabled();
      expect(screen.queryByText('Sandbox not found.')).toBeNull();
    });
  });

  it('clears history data when the server rejects current admin access', async () => {
    vi.mocked(getAdminSandboxHistory).mockRejectedValue(
      new APIError('FORBIDDEN', 'Admin access required', 403),
    );
    render(<AdminSandboxPage />);
    expect(
      await screen.findByRole('heading', { name: 'Admin access required' }),
    ).toBeInTheDocument();
    expect(screen.queryByText('Main task')).not.toBeInTheDocument();
  });
});
