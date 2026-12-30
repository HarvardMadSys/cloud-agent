// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { chooseOption } from '@/components/ui/__tests__/select';
import {
  deleteAdminSandbox,
  getAdminSandbox,
  getAdminSandboxes,
  stopAdminSandbox,
  type AdminSandbox,
} from '@/lib/api/adminSandboxes';
import { getAdminOverview } from '@/lib/api/adminOverview';
import { getComputeServers } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import {
  adminSandbox,
  adminSandboxDetail,
  adminSandboxUsage as usage,
  SANDBOX_OBSERVED_AT as observedAt,
} from '@/test/adminSandboxes';
import { quietOverview } from '@/test/adminOverview';
import { serverHost, serversNamed } from '@/test/compute';
import { deferred } from '@/test/deferred';
import { fakePollTimers } from '@/test/pollTimers';

import AdminSandboxesPage from './page';

const auth = vi.hoisted(() => ({ id: 'admin-one' }));
const router = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock('next/navigation', async (importOriginal) => ({
  ...(await importOriginal<typeof import('next/navigation')>()),
  useSearchParams: () => new URLSearchParams(window.location.search),
  useRouter: () => router,
}));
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
        id: auth.id,
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    },
  }),
}));
vi.mock('@/lib/api/adminOverview');
vi.mock('@/lib/api/adminSandboxes', () => ({
  archiveAdminSandbox: vi.fn(),
  deleteAdminSandbox: vi.fn(),
  getAdminSandboxes: vi.fn(),
  getAdminSandbox: vi.fn(),
  restoreAdminSandbox: vi.fn(),
  restoreAdminSandboxCheckpoint: vi.fn(),
  stopAdminSandbox: vi.fn(),
}));

type Read = typeof getAdminSandboxes;
type Answer = Awaited<ReturnType<Read>>;

/** Every sandbox of the server that answers. */
let fleet: AdminSandbox[] = [];
/** The reads of a whole list, apart from those that only count one. */
const list = vi.fn<Read>();

function page(rows: AdminSandbox[], next: string | null = null): Answer {
  return { sandboxes: rows, next_cursor: next, total_count: rows.length, observed_at: observedAt };
}
/** What the server lists for these filters. */
function answer({ state = 'running', include_archived }: NonNullable<Parameters<Read>[0]> = {}) {
  return page(
    fleet.filter(
      (row) => (state === 'all' || row.state === state) && (include_archived || !row.archived_at),
    ),
  );
}

const refresh = () => fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
const titles = () =>
  within(screen.getByRole('table'))
    .getAllByRole('rowheader')
    .map((header) => within(header).getByRole('link').textContent);
const row = (name: string) => screen.getByRole('link', { name }).closest('tr')!;
const figure = (label: string) =>
  screen.getByText(label, { selector: 'dt' }).closest('div')!.textContent;
const view = (name: RegExp) =>
  within(screen.getByRole('group', { name: 'Show' })).getByRole('button', { name });
const tick = (name: string) => fireEvent.click(screen.getByRole('checkbox', { name }));
const openFilters = () =>
  fireEvent.click(screen.getByRole('button', { name: /^Sort and filter/, expanded: false }));
const choose = (filter: string, option: string) =>
  chooseOption(screen.getByRole('combobox', { name: filter }), option);
const yes = () => document.querySelector<HTMLButtonElement>('button[data-confirm]');
function menu(name: string, item: string) {
  fireEvent.click(screen.getByRole('button', { name: `Actions for ${name}` }));
  fireEvent.click(screen.getByRole('menuitem', { name: item }));
}

async function open(rows: AdminSandbox[] = fleet) {
  fleet = rows;
  const shown = render(<AdminSandboxesPage />);
  await act(async () => {});
  return shown;
}

beforeEach(() => {
  vi.resetAllMocks();
  auth.id = 'admin-one';
  fleet = [adminSandbox('one')];
  window.history.replaceState(null, '', '/admin/sandboxes');
  list.mockImplementation(async (filters) => answer(filters));
  vi.mocked(getAdminOverview).mockResolvedValue(
    quietOverview({ turns: { running: 4, waiting: 1 } }),
  );
  vi.mocked(getAdminSandboxes).mockImplementation(async (filters, signal) =>
    filters?.limit === 1 ? answer(filters) : list(filters, signal),
  );
  vi.mocked(getAdminSandbox).mockImplementation(async (id) => ({
    ...adminSandboxDetail(id),
    sandbox: fleet.find((sandbox) => sandbox.id === id) ?? adminSandbox(id),
  }));
  vi.mocked(stopAdminSandbox).mockImplementation(async (id) => adminSandboxDetail(id));
  vi.mocked(deleteAdminSandbox).mockImplementation(async (id) =>
    adminSandboxDetail(id, { deletion_state: 'pending' }),
  );
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe('the map of the running sandboxes', () => {
  const map = () => screen.getByRole('region', { name: 'By server' });
  const key = (name: RegExp) =>
    within(within(map()).getByRole('group', { name: 'Activity' })).getByRole('button', { name });
  const cells = () => [...map().querySelectorAll<HTMLAnchorElement>('a[data-id]')];
  const lit = () => cells().flatMap((one) => ('off' in one.dataset ? [] : [one.dataset.id]));
  const rows = [
    adminSandbox('turn', { active_attempt_count: 1 }),
    adminSandbox('idle', { last_incident: 'agent_restarted' }),
    adminSandbox('far', { host: 'host-two', active_operation_count: 1 }),
  ];

  it('has a cell for each, and filters the list by its key and its servers', async () => {
    await open(rows);
    expect(cells().map(({ dataset }) => dataset.id)).toEqual(['idle', 'turn', 'far']);
    expect(map()).toHaveTextContent('host-one1 running, 1 idle');
    expect(key(/^Running a turn/)).toHaveTextContent('Running a turn 1');
    expect(within(map()).queryByRole('button', { name: /^Silent/ })).toBeNull();

    fireEvent.click(key(/^In use/));
    expect(titles()).toEqual(['Task far']);
    expect(lit()).toEqual(['far']);
    expect(window.location.search).toBe('?activity=busy');
    fireEvent.click(key(/^In use/));

    const server = within(map()).getByRole('button', { name: 'host-one' });
    fireEvent.click(server);
    expect(server).toHaveAttribute('aria-pressed', 'true');
    expect(lit()).toEqual(['idle', 'turn']);
    fireEvent.click(server);
    expect(lit()).toHaveLength(3);
    fireEvent.click(key(/^Incident/));
    expect(titles()).toEqual(['Task idle']);
  });

  it('opens the sandbox of a cell, and ticks it instead while rows are ticked', async () => {
    await open(rows);
    fireEvent.click(cells()[0]);
    expect(router.push).toHaveBeenCalledWith('/admin/sandboxes/idle');
    tick('Select Task turn');
    fireEvent.click(cells()[0]);
    expect(router.push).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('checkbox', { name: 'Select Task idle' })).toBeChecked();
    expect(cells().filter(({ dataset }) => 'ringed' in dataset)).toHaveLength(2);
  });

  it('reads out the cell under the mouse', async () => {
    await open(rows);
    fireEvent.pointerOver(cells()[0]);
    expect(map()).toHaveTextContent(
      'Task idle · Idle 1m · Does not stop by itself · Incident: agent restarted',
    );
    fireEvent.pointerLeave(cells()[0].closest('[class*=blocks]')!);
    expect(map()).not.toHaveTextContent('Does not stop by itself');
  });

  it('claims nothing of a silent server but how long it has been', async () => {
    const heard = new Date(Date.parse(observedAt) - 42 * 60_000).toISOString();
    await open([
      adminSandbox('mute', { host_last_heartbeat_at: heard }),
      adminSandbox('one', { host: 'host-two' }),
    ]);
    expect(map()).toHaveTextContent('host-oneSilent 42m');
    expect(key(/^Silent/)).toHaveTextContent('Silent 1');
    expect(key(/^Idle/)).toHaveTextContent('Idle 1');
    expect(figure('Running')).toBe('Running21 idle');
    fireEvent.click(key(/^Idle/));
    expect(titles()).toEqual(['Task one']);
  });

  it('does not call servers silent for the time since a list was read', async () => {
    fakePollTimers();
    await open([adminSandbox('one')]);
    expect(key(/^Idle/)).toHaveTextContent('Idle 1');
    list.mockRejectedValue(new APIError('SERVER_ERROR', 'boom', 500));
    await act(async () => vi.advanceTimersByTimeAsync(300_000));
    expect(key(/^Idle/)).toHaveTextContent('Idle 1');
    expect(figure('Running')).toBe('Running11 idle');
  });

  it('counts in its key what each choice leaves, and keeps one that is let go of', async () => {
    window.history.replaceState(null, '', '/admin/sandboxes?host=host-two&activity=silent');
    await open(rows);
    expect(key(/^Running a turn/)).toHaveTextContent('Running a turn 0');
    expect(key(/^In use/)).toHaveTextContent('In use 1');
    fireEvent.click(key(/^Silent/));
    expect(key(/^Silent/)).toHaveAttribute('aria-pressed', 'false');
  });

  it('ticks no cell whose row is not in the list', async () => {
    await open(rows);
    fireEvent.click(within(map()).getByRole('button', { name: 'host-one' }));
    tick('Select Task turn');
    const far = cells().find(({ dataset }) => dataset.id === 'far')!;
    fireEvent.click(far);
    expect(router.push).not.toHaveBeenCalled();
    expect('ringed' in far.dataset).toBe(false);
  });

  it('keeps a server past the first ones once it was chosen', async () => {
    const many = Array.from({ length: 10 }, (_, at) => adminSandbox(`${at}`, { host: `h-${at}` }));
    await open(many);
    const servers = () => within(map()).getAllByRole('button', { name: /^h-/ });
    const names = servers().map(({ dataset }) => dataset.server);
    cleanup();
    const folded = many.find(({ host }) => !names.includes(host))!.host;
    window.history.replaceState(null, '', `/admin/sandboxes?host=${folded}`);
    await open(many);
    const chosen = within(map()).getByRole('button', { name: folded });
    chosen.focus();
    fireEvent.click(chosen);
    expect(chosen).toHaveAttribute('aria-pressed', 'false');
    expect(chosen).toHaveFocus();
  });

  it('focuses the first server that Show all adds', async () => {
    await open(
      Array.from({ length: 10 }, (_, at) => adminSandbox(`${at}`, { host: `host-${at}` })),
    );
    const before = within(map()).getAllByRole('button', { name: /^host-/ });
    fireEvent.click(within(map()).getByRole('button', { name: 'Show all 10 servers' }));
    expect(within(map()).getAllByRole('button', { name: /^host-/ })).toHaveLength(10);
    expect(document.activeElement).toHaveAttribute('data-server', `host-${before.length}`);
  });

  it('is there for the running ones alone, and says so when there are none', async () => {
    await open([adminSandbox('gone', { state: 'stopped' })]);
    expect(map()).toHaveTextContent('No server has a sandbox running.');
    expect(cells()).toHaveLength(0);
  });
});

describe('the list of sandboxes', () => {
  it('names each server and links to it, and each task to its sandbox', async () => {
    vi.mocked(getComputeServers).mockResolvedValue({
      allocations: [{ id: 'alloc', name: 'maple' }],
      hosts: [{ host: 'host-one', allocation_id: 'alloc' }],
    } as Awaited<ReturnType<typeof getComputeServers>>);
    await open([adminSandbox('sandbox/one', { title: 'Fix login', member_count: 1 })]);
    expect(screen.getByRole('link', { name: 'Fix login' })).toHaveAttribute(
      'href',
      '/admin/sandboxes/sandbox%2Fone',
    );
    const line = row('Fix login');
    expect(await within(line).findByRole('link', { name: 'maple' })).toHaveAttribute(
      'href',
      '/admin/servers/alloc',
    );
    expect(line).toHaveTextContent('org/repo · Codex');
    expect(line).toHaveTextContent('owner-one');
    expect(line).toHaveTextContent('Idle');
    expect(within(line).getAllByText('No reading')).toHaveLength(2);
  });

  it('names a server that was added by hand by what its machine reported', async () => {
    vi.mocked(getComputeServers).mockResolvedValue({
      ...serversNamed({}),
      hosts: [serverHost('host-one', 'online', { physical_host: 'box' })],
    });
    await open([adminSandbox('sandbox/one', { title: 'Fix login' })]);
    const link = await within(row('Fix login')).findByRole('link', { name: 'box' });
    expect(link).toHaveAttribute('href', '/admin/servers/host-one');
    expect(link).toHaveAttribute('title', 'box · host-one');
  });

  it('calls a task without a title what Activity does, with the end of its ID in the second line', async () => {
    await open([adminSandbox('sandbox/one', { title: null })]);
    const line = row('Untitled');
    expect(line).toHaveTextContent('Untitled…ox/one · org/repo · Codex');
    expect(within(line).getByTitle('thread-sandbox/one')).toBeInTheDocument();
    expect(
      within(line).getByRole('button', { name: 'Actions for Untitled thread-sandbox/one' }),
    ).toBeInTheDocument();
  });

  it('shows what is used of the limits, and that an old reading is old', async () => {
    await open([
      adminSandbox('one', {
        resource_usage: usage({ cpu_cores: 1, memory_bytes: 3.4 * 1024 ** 3 }),
      }),
      adminSandbox('two', { resource_usage: usage({ age_seconds: 200, stale: true }) }),
      adminSandbox('three', {
        resource_usage: usage({ cpu_cores: null, memory_limit_bytes: null }),
      }),
    ]);
    expect(row('Task one')).toHaveTextContent('50%');
    expect(row('Task one')).toHaveTextContent('85%');
    expect(within(row('Task one')).getByTitle('1.00 cores of 2 cores')).toBeInTheDocument();
    expect(within(row('Task two')).getAllByText('Read 3m ago')).toHaveLength(2);
    // With no limit there is no share, and the amount stands for it.
    expect(within(row('Task three')).getByTitle('1 MiB of 4 GiB configured')).toHaveTextContent(
      '1 MiB',
    );
    expect(within(row('Task three')).getByText('No reading')).toBeInTheDocument();
  });

  it('says that a server is silent after three missed answers, by the server’s clock', async () => {
    fakePollTimers();
    // The browser's own clock is a day off.
    vi.setSystemTime(new Date('2026-10-11T10:00:00Z'));
    await open([
      adminSandbox('fresh'),
      adminSandbox('silent', { host: 'host-two', host_last_heartbeat_at: '2026-10-10T09:18:00Z' }),
      adminSandbox('never', { host: 'host-three', host_last_heartbeat_at: null }),
    ]);
    expect(row('Task silent')).toHaveTextContent('Silent 42m');
    // On a phone, where the server's column folds, the line stands under the state.
    expect(row('Task silent')).toHaveTextContent('Server silent 42m');
    expect(row('Task never')).toHaveTextContent('Silent');
    expect(row('Task fresh')).not.toHaveTextContent('Silent');
    await act(async () => vi.advanceTimersByTimeAsync(20_000));
    expect(row('Task fresh')).not.toHaveTextContent('Silent');
    // Without another answer nobody knows whether it is silent, and the rows say what the map says.
    list.mockRejectedValue(new APIError('SERVER_ERROR', 'boom', 500));
    await act(async () => vi.advanceTimersByTimeAsync(300_000));
    expect(row('Task fresh')).not.toHaveTextContent('Silent');
    expect(screen.getByRole('button', { name: /^Silent/ })).toHaveTextContent('Silent 2');
    expect(row('Task silent')).toHaveTextContent('Silent 47m');
  });

  it('keeps the map away while a list that failed is asked for again', async () => {
    fakePollTimers();
    list.mockRejectedValue(new APIError('SERVER_ERROR', 'boom', 500));
    render(<AdminSandboxesPage />);
    await act(async () => vi.advanceTimersByTimeAsync(1_000));
    const region = () => screen.queryByRole('region', { name: 'By server' });
    expect(region()).toBeNull();
    list.mockImplementation(() => new Promise(() => {}));
    await act(async () => vi.advanceTimersByTimeAsync(31_000));
    expect(region()).toBeNull();
  });

  it('says so of a sandbox that has stopped or is lost too, but not of a deleted one', async () => {
    window.history.replaceState(null, '', '/admin/sandboxes?state=all');
    const silent = { host_last_heartbeat_at: '2026-10-10T09:18:00Z' };
    await open([
      adminSandbox('stopped', { state: 'stopped', ...silent }),
      adminSandbox('lost', { state: 'lost', ...silent }),
      adminSandbox('cold', { state: 'cold', ...silent }),
      adminSandbox('deleted', { state: 'lost', deletion_state: 'deleted', ...silent }),
    ]);
    for (const name of ['Task stopped', 'Task lost', 'Task cold'])
      expect(row(name)).toHaveTextContent('Silent 42m');
    expect(row('Task deleted')).not.toHaveTextContent('Silent');
  });

  it('lets the ages tick without drawing the rows again', async () => {
    fakePollTimers();
    vi.setSystemTime(new Date(observedAt));
    let drawn = 0;
    const old = adminSandbox('one', {
      resource_usage: usage({ age_seconds: 200, stale: true, cpu_cores: 1 }),
    });
    Object.defineProperty(old, 'cpu_limit', {
      get: () => {
        drawn += 1;
        return '2';
      },
    });
    await open([old]);
    expect(row('Task one')).toHaveTextContent('Read 3m ago');
    const before = drawn;
    expect(before).toBeGreaterThan(0);
    await act(async () => vi.advanceTimersByTimeAsync(20_000));
    expect(drawn).toBe(before);
    await act(async () => vi.advanceTimersByTimeAsync(9_000));
    expect(drawn).toBe(before);
  });

  it('counts the time that later pages took in the age of the first', async () => {
    fakePollTimers();
    const rest = deferred<Answer>();
    // 85 of the 90 seconds before its page was read.
    const quiet = '2026-10-10T09:58:35Z';
    list
      .mockResolvedValueOnce(page([adminSandbox('one', { host_last_heartbeat_at: quiet })], 'next'))
      .mockReturnValueOnce(rest.promise);
    await open();
    await act(async () => vi.advanceTimersByTimeAsync(100_000));
    const later = '2026-10-10T10:01:40Z';
    await act(async () =>
      rest.resolve({
        ...page([adminSandbox('two', { host: 'host-two', host_last_heartbeat_at: later })]),
        observed_at: later,
      }),
    );
    expect(row('Task one')).toHaveTextContent('Silent');
    expect(row('Task two')).not.toHaveTextContent('Silent');
  });

  it('goes by the latest answer that any row of a server tells of', async () => {
    await open([
      adminSandbox('new'),
      adminSandbox('old', { host_last_heartbeat_at: '2026-10-10T09:18:00Z' }),
    ]);
    expect(row('Task old')).not.toHaveTextContent('Silent');
  });

  it('is shown once every page is read, not before', async () => {
    const rest = deferred<Answer>();
    list
      .mockResolvedValueOnce(page([adminSandbox('one')], 'next+page'))
      .mockReturnValueOnce(rest.promise);
    await open();
    expect(screen.queryByText('Task one')).not.toBeInTheDocument();
    await act(async () => rest.resolve(page([adminSandbox('two', { user_id: 'owner-two' })])));
    expect(titles()).toEqual(['Task one', 'Task two']);
    expect(list).toHaveBeenLastCalledWith(
      { limit: 200, sync: true, cursor: 'next+page' },
      expect.any(AbortSignal),
    );
  });

  it('says that there are none, and nothing of the kind when they cannot be read', async () => {
    await open([]);
    expect(screen.getByText('No running sandboxes.')).toBeInTheDocument();
    cleanup();
    auth.id = 'admin-two';
    list.mockRejectedValue(new APIError('SERVER_ERROR', 'boom', 500));
    await open();
    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(screen.queryByText('No running sandboxes.')).not.toBeInTheDocument();
    cleanup();
    auth.id = 'admin-three';
    list.mockResolvedValue(page([adminSandbox('one')], 'repeated-cursor'));
    await open();
    expect(screen.getByRole('alert')).toHaveTextContent('complete sandbox list');
    expect(screen.queryByText('Task one')).not.toBeInTheDocument();
  });

  it('keeps the last complete list when a later page of a refresh fails', async () => {
    await open();
    list
      .mockResolvedValueOnce(page([adminSandbox('new')], 'next'))
      .mockRejectedValueOnce(new APIError('SERVER_ERROR', 'boom', 500));
    refresh();
    expect(await screen.findByText(/Server error\. Please try again/)).toBeInTheDocument();
    expect(titles()).toEqual(['Task one']);
    list.mockImplementation(async (filters) => answer(filters));
    vi.mocked(getAdminOverview).mockResolvedValue(
      quietOverview({ turns: { running: 4, waiting: 1 } }),
    );
    fleet = [];
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('No running sandboxes.')).toBeInTheDocument();
  });

  it('shows no private row once access is lost', async () => {
    await open();
    list.mockRejectedValue(new APIError('FORBIDDEN', 'no', 403));
    refresh();
    expect(
      await screen.findByText('Sandboxes across users are visible to admins only.'),
    ).toBeInTheDocument();
    expect(screen.queryByText('Task one')).not.toBeInTheDocument();
    expect(screen.queryByText('owner-one')).not.toBeInTheDocument();
  });

  it('shows the next user nothing of the one before, also from a late answer', async () => {
    const early = deferred<Answer>();
    list.mockReturnValueOnce(early.promise);
    const shown = await open();
    auth.id = 'admin-two';
    fleet = [adminSandbox('theirs')];
    shown.rerender(<AdminSandboxesPage />);
    await screen.findByText('Task theirs');
    await act(async () => early.resolve(page([adminSandbox('one')])));
    expect(titles()).toEqual(['Task theirs']);
  });

  it('is read every 30 seconds, one read at a time, until the page is left', async () => {
    fakePollTimers();
    const shown = await open();
    await act(async () => vi.advanceTimersByTimeAsync(29_999));
    expect(list).toHaveBeenCalledTimes(1);
    const slow = deferred<Answer>();
    list.mockReturnValueOnce(slow.promise);
    await act(async () => vi.advanceTimersByTimeAsync(1));
    expect(list).toHaveBeenCalledTimes(2);
    await act(async () => vi.advanceTimersByTimeAsync(60_000));
    expect(list).toHaveBeenCalledTimes(2);
    await act(async () => slow.resolve(answer()));
    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    expect(list).toHaveBeenCalledTimes(3);
    shown.unmount();
    await act(async () => vi.advanceTimersByTimeAsync(60_000));
    expect(list).toHaveBeenCalledTimes(3);
  });
});

describe('the figures over the list', () => {
  it('count the running sandboxes, and only fresh readings', async () => {
    await open([
      adminSandbox('one', { active_attempt_count: 1, resource_usage: usage() }),
      adminSandbox('two', {
        host: 'host-two',
        resource_usage: usage({ cpu_cores: 99, memory_bytes: 99 * 1024 ** 3, stale: true }),
      }),
      adminSandbox('three'),
    ]);
    expect(figure('Running')).toBe('Running32 idle');
    // The Overview's count, which a silent server's turns are in as well.
    expect(figure('Turns running')).toBe('Turns running41 waiting');
    expect(figure('Tasks')).toBe('Tasks6on 2 servers');
    expect(figure('CPU in use')).toBe('CPU in use0.25 cores1 of 3 measured');
    expect(figure('Memory in use')).toBe('Memory in use1 MiB1 of 3 measured');
  });

  it('stay those of the running sandboxes in another view', async () => {
    await open([adminSandbox('one'), adminSandbox('two', { state: 'stopped' })]);
    fireEvent.click(view(/^Stopped/));
    await waitFor(() => expect(titles()).toEqual(['Task two']));
    expect(figure('Running')).toBe('Running11 idle');
  });

  it('leave out a reading that grows old while the list cannot be read', async () => {
    fakePollTimers();
    vi.setSystemTime(new Date(observedAt));
    await open([adminSandbox('one', { resource_usage: usage({ age_seconds: 89 }) })]);
    expect(figure('CPU in use')).toContain('0.25 cores');
    list.mockRejectedValue(new APIError('SERVER_ERROR', 'boom', 500));
    refresh();
    await act(async () => vi.advanceTimersByTimeAsync(2_000));
    expect(figure('CPU in use')).toBe('CPU in use—0 of 1 measured');
    expect(row('Task one')).toHaveTextContent('Read 1m ago');
  });
});

describe('what is read beside the list', () => {
  const counted = () =>
    vi
      .mocked(getAdminSandboxes)
      .mock.calls.flatMap(([filters]) => (filters?.limit === 1 ? [filters] : []));
  const boom = () => Promise.reject(new APIError('SERVER_ERROR', 'boom', 500));

  it('waits for a count that takes longer than 30 seconds, and shows it', async () => {
    fakePollTimers();
    await open([adminSandbox('one')]);
    expect(view(/^Stopped/)).toHaveTextContent('Stopped 0');
    fleet = [adminSandbox('one'), adminSandbox('two', { state: 'stopped' })];
    vi.mocked(getAdminSandboxes).mockImplementation(async (filters, signal) => {
      if (filters?.limit !== 1) return list(filters, signal);
      await new Promise((resolve) => setTimeout(resolve, 40_000));
      return answer(filters);
    });
    // The page draws only between two steps.
    for (let seconds = 0; seconds < 80; seconds += 5)
      await act(async () => vi.advanceTimersByTimeAsync(5_000));
    expect(view(/^Stopped/)).toHaveTextContent('Stopped 1');
  });

  it('asks only what has changed among the running ones, and counts two lists at most', async () => {
    fakePollTimers();
    list.mockImplementation(async (filters) => ({ ...answer(filters), change_cursor: 'latest' }));
    await open([adminSandbox('one'), adminSandbox('two', { state: 'stopped' })]);
    const other = async (name: RegExp) => {
      list.mockClear();
      vi.mocked(getAdminSandboxes).mockClear();
      fireEvent.click(view(name));
      await act(async () => {});
      const running = list.mock.calls.flatMap(([filters]) => (filters?.state ? [] : [filters]));
      // It goes on from the running list that was on screen.
      expect(running).toEqual([{ limit: 200, sync: true, cursor: 'latest' }]);
      vi.mocked(getAdminSandboxes).mockClear();
      list.mockClear();
      await act(async () => vi.advanceTimersByTimeAsync(30_000));
      expect(list).toHaveBeenCalledTimes(2);
      for (const [filters] of list.mock.calls) expect(filters?.cursor).toBe('latest');
      return counted();
    };
    expect(await other(/^Stopped/)).toEqual([
      { limit: 1, state: 'all' },
      { limit: 1, state: 'all', include_archived: true },
    ]);
    fireEvent.click(view(/^Running/));
    await act(async () => {});
    // This list has them all.
    expect(await other(/^Removed/)).toEqual([]);
    expect(view(/^Stopped/)).toHaveTextContent('Stopped 1');
  });

  it('takes the count of the view that is on from its list', async () => {
    await open([adminSandbox('one'), adminSandbox('two', { state: 'stopped' })]);
    fireEvent.click(view(/^Stopped/));
    await waitFor(() => expect(titles()).toEqual(['Task two']));
    // A list that is read again shows its own rows, whatever was counted before.
    list.mockImplementation(async (filters) => {
      if (filters?.state !== 'stopped') return answer(filters);
      return page([
        adminSandbox('two', { state: 'stopped' }),
        adminSandbox('new', { state: 'stopped' }),
      ]);
    });
    refresh();
    await waitFor(() => expect(titles()).toHaveLength(2));
    expect(view(/^Stopped/)).toHaveTextContent('Stopped 2');
  });

  it('says from when the figures and the counts are once they cannot be read', async () => {
    await open([adminSandbox('one'), adminSandbox('two', { state: 'stopped' })]);
    fireEvent.click(view(/^Stopped/));
    await waitFor(() => expect(titles()).toEqual(['Task two']));
    expect(screen.queryByText(/Could not/)).not.toBeInTheDocument();

    vi.mocked(getAdminSandboxes).mockImplementation(async (filters, signal) => {
      if (filters?.limit === 1 || filters?.state !== 'stopped') return boom();
      return list(filters, signal);
    });
    refresh();
    const told = await screen.findByText(
      /^Could not refresh the figures and counts\. Showing .*\d\d:\d\d\.$/,
    );
    expect(told.closest('[role=status]')).toHaveTextContent('Server error');
    // What they show stays.
    expect(figure('Running')).toBe('Running11 idle');
    expect(view(/^Removed/)).toHaveTextContent('Removed 0');

    vi.mocked(getAdminSandboxes).mockImplementation(async (filters) => answer(filters));
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(screen.queryByText(/Could not/)).not.toBeInTheDocument());
  });

  it('says that the counts could not be read, where there are none from before', async () => {
    vi.mocked(getAdminSandboxes).mockImplementation(async (filters, signal) =>
      filters?.limit === 1 ? boom() : list(filters, signal),
    );
    await open();
    expect(await screen.findByText('Could not read the counts.')).toBeInTheDocument();
    expect(titles()).toEqual(['Task one']);
  });
});

describe('the views and filters', () => {
  const removed = { archived_at: observedAt };

  it('count what each view holds, and list it', async () => {
    await open([
      adminSandbox('one'),
      adminSandbox('two', { state: 'stopped' }),
      adminSandbox('three', { state: 'stopped' }),
      adminSandbox('gone', { state: 'lost', deletion_state: 'deleted', ...removed }),
    ]);
    expect(view(/^Running/)).toHaveTextContent('Running 1');
    expect(view(/^Stopped/)).toHaveTextContent('Stopped 2');
    expect(view(/^Removed/)).toHaveTextContent('Removed 1');
    fireEvent.click(view(/^Removed/));
    await waitFor(() => expect(titles()).toEqual(['Task gone']));
    expect(row('Task gone')).toHaveTextContent('Deleted');
    expect(window.location.search).toBe('?state=all&archived=only');
    fireEvent.click(view(/^Stopped/));
    await waitFor(() => expect(titles()).toEqual(['Task three', 'Task two']));
    expect(window.location.search).toBe('?state=stopped');
  });

  it('list the removed beside the others from an address saved before, and say which', async () => {
    window.history.replaceState(null, '', '/admin/sandboxes?state=all&archived=1');
    await open([adminSandbox('one'), adminSandbox('two', { state: 'stopped', ...removed })]);
    expect(titles()).toEqual(['Task one', 'Task two']);
    expect(row('Task two')).toHaveTextContent('Removed from the list');
    expect(row('Task one')).not.toHaveTextContent('Removed from the list');
    expect(list).toHaveBeenCalledWith(
      { limit: 200, state: 'all', include_archived: true, sync: true },
      expect.any(AbortSignal),
    );
  });

  it('ignore a list that comes after another was chosen', async () => {
    await open([adminSandbox('one'), adminSandbox('two', { state: 'stopped' })]);
    const late = deferred<Answer>();
    list.mockReturnValueOnce(late.promise);
    refresh();
    fireEvent.click(view(/^Stopped/));
    await waitFor(() => expect(titles()).toEqual(['Task two']));
    await act(async () => late.resolve(page([adminSandbox('one')])));
    expect(titles()).toEqual(['Task two']);
  });

  it('narrow the list without reading it again, and are all cleared at once', async () => {
    await open([
      adminSandbox('a', { active_attempt_count: 1 }),
      adminSandbox('b'),
      adminSandbox('c', { host: 'host-two' }),
      adminSandbox('d', { host: 'host-two', active_attempt_count: 1 }),
    ]);
    openFilters();
    choose('Server', 'host-one');
    expect(titles()).toEqual(['Task a', 'Task b']);
    choose('Activity', 'Idle');
    expect(titles()).toEqual(['Task b']);
    expect(screen.getByText('1 of 4 sandboxes', { selector: '[role=status]' })).toBeInTheDocument();
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search sandboxes' }), {
      target: { value: 'nothing such' },
    });
    expect(await screen.findByText('No sandboxes match')).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: 'Clear filters' })[0]);
    expect(titles()).toHaveLength(4);
    // What the search may find in the other lists was read, and this one not again.
    expect(list).toHaveBeenCalledTimes(2);
    expect(list.mock.lastCall![0]).toMatchObject({ state: 'all', include_archived: true });
  });

  it.each([
    '  FIX LOGIN  ',
    'org/one',
    'opencode',
    'owner-9',
    'host-9',
    'sandbox-9',
    'container-9',
    'name-9',
  ])('find a sandbox by %j', async (search) => {
    const wanted = adminSandbox('sandbox-9', {
      title: 'Fix login',
      repo: 'org/one',
      runtime_id: 'opencode',
      user_id: 'owner-9',
      host: 'host-9',
      container_id: 'container-9',
      container_name: 'name-9',
    });
    await open([wanted, adminSandbox('other')]);
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search sandboxes' }), {
      target: { value: search },
    });
    await waitFor(() => expect(titles()).toEqual(['Fix login']));
  });

  it('sort by a heading, with what is unknown last both ways', async () => {
    await open([
      adminSandbox('low', { resource_usage: usage({ cpu_cores: 0.2 }) }),
      adminSandbox('none'),
      adminSandbox('high', { resource_usage: usage({ cpu_cores: 1 }) }),
    ]);
    const heading = () => screen.getByRole('columnheader', { name: /CPU/ });
    fireEvent.click(within(heading()).getByRole('button'));
    expect(titles()).toEqual(['Task high', 'Task low', 'Task none']);
    expect(heading()).toHaveAttribute('aria-sort', 'descending');
    fireEvent.click(within(heading()).getByRole('button'));
    expect(titles()).toEqual(['Task low', 'Task high', 'Task none']);
    expect(heading()).toHaveAttribute('aria-sort', 'ascending');
    expect(list).toHaveBeenCalledTimes(1);
  });

  it('show the value that the list is sorted by where no column has it', async () => {
    await open([
      adminSandbox('few', { member_count: 1, last_activity_at: '2026-10-10T09:00:00Z' }),
      adminSandbox('many', { member_count: 5, last_activity_at: '2026-10-10T09:58:00Z' }),
    ]);
    openFilters();
    choose('Sort by', 'Tasks');
    expect(titles()).toEqual(['Task many', 'Task few']);
    expect(row('Task many')).toHaveTextContent('5 tasks');
    choose('Sort by', 'Last active');
    expect(row('Task few')).toHaveTextContent('Active 1h ago');
    choose('Order', 'Ascending');
    expect(titles()).toEqual(['Task few', 'Task many']);
  });
});

describe('changing sandboxes from the list', () => {
  it('stops one from its menu, and keeps it in sight while the server stops it', async () => {
    await open([adminSandbox('one'), adminSandbox('two', { active_attempt_count: 1 })]);
    fireEvent.click(screen.getByRole('button', { name: 'Actions for Task two' }));
    expect(screen.queryByRole('menuitem', { name: 'Stop' })).not.toBeInTheDocument();
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    menu('Task one', 'Stop');
    await waitFor(() => expect(yes()).not.toBeNull());
    fleet = [adminSandbox('one', { state: 'stopping' }), fleet[1]];
    fireEvent.click(yes()!);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await waitFor(() => expect(row('Task one')).toHaveTextContent('Stopping'));
    expect(window.location.search).toBe('?state=all');
  });

  it('deletes what was asked about, though the list was read again and the row is gone', async () => {
    await open([adminSandbox('one'), adminSandbox('two')]);
    menu('Task one', 'Delete without archive');
    const phrase = await screen.findByLabelText('Type the phrase below to confirm');
    fireEvent.change(phrase, { target: { value: 'delete 1 sandbox' } });

    // Another sandbox takes the row's place, and later the row has a new container.
    for (const next of [
      [adminSandbox('two')],
      [adminSandbox('one', { generation: 9, container_id: 'newer' }), adminSandbox('two')],
      [adminSandbox('two')],
    ]) {
      fleet = next;
      refresh();
      await waitFor(() => expect(list.mock.lastCall).toBeDefined());
      await act(async () => {});
    }
    expect(titles()).toEqual(['Task two']);
    const dialog = screen.getByRole('dialog', { name: 'Delete this sandbox without archive?' });
    expect(dialog).toHaveTextContent('Task one one');
    expect(phrase).toHaveValue('delete 1 sandbox');

    fireEvent.click(yes()!);
    await waitFor(() => expect(deleteAdminSandbox).toHaveBeenCalledOnce());
    expect(deleteAdminSandbox).toHaveBeenCalledWith(
      'one',
      {
        generation: 4,
        container_id: 'container-one',
        last_activity_at: '2026-10-10T09:59:00Z',
      },
      expect.any(AbortSignal),
      true,
      true,
    );
  });

  it('acts on the ticked rows, which a refresh in the question does not change', async () => {
    await open([adminSandbox('one'), adminSandbox('two'), adminSandbox('three')]);
    tick('Select Task one');
    tick('Select Task two');
    const bar = screen.getByRole('group', { name: '2 selected' });
    fireEvent.click(within(bar).getByRole('button', { name: 'Archive and delete' }));
    await screen.findByRole('list', { name: 'Sandboxes' });
    fleet = [adminSandbox('three'), adminSandbox('four')];
    refresh();
    await act(async () => {});
    fireEvent.click(yes()!);
    await screen.findByText('2 of 2 sandboxes accepted.');
    expect(vi.mocked(deleteAdminSandbox).mock.calls.map(([id]) => id)).toEqual(['one', 'two']);
  });

  it('does not tick a row again that left the list and came back', async () => {
    await open([adminSandbox('one'), adminSandbox('two')]);
    tick('Select Task one');
    tick('Select Task two');
    fleet = [adminSandbox('two')];
    refresh();
    await screen.findByRole('group', { name: '1 selected' });
    fleet = [adminSandbox('one'), adminSandbox('two')];
    refresh();
    await waitFor(() => expect(titles()).toHaveLength(2));
    expect(screen.getByRole('checkbox', { name: 'Select Task one' })).not.toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'Select Task two' })).toBeChecked();
  });

  it('keeps ticked what a batch did not change, with the results until they are closed', async () => {
    await open([adminSandbox('one'), adminSandbox('two')]);
    vi.mocked(deleteAdminSandbox).mockImplementation(async (id) => {
      if (id === 'two') throw new APIError('CONFLICT', 'Changed meanwhile', 409);
      return adminSandboxDetail(id, { deletion_state: 'pending' });
    });
    tick('Select Task one');
    tick('Select Task two');
    fireEvent.click(screen.getByRole('button', { name: 'Archive and delete' }));
    await waitFor(() => expect(yes()).not.toBeNull());
    fireEvent.click(yes()!);
    await screen.findByText('1 of 2 sandboxes accepted.');
    expect(screen.getByRole('list', { name: 'Results' })).toHaveTextContent('Changed meanwhile');
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.getByRole('checkbox', { name: 'Select Task one' })).not.toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'Select Task two' })).toBeChecked();
  });

  const bar = () => screen.queryByRole('group', { name: /selected$/ });

  it('forgets the ticks with another view, also when that cannot be read', async () => {
    await open([adminSandbox('one'), adminSandbox('two', { state: 'stopped' })]);
    tick('Select Task one');
    expect(bar()).toBeInTheDocument();
    list.mockImplementation(async (filters) => {
      if (filters?.state === 'stopped') throw new APIError('SERVER_ERROR', 'boom', 500);
      return answer(filters);
    });
    fireEvent.click(view(/^Stopped/));
    expect(bar()).not.toBeInTheDocument();
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(bar()).not.toBeInTheDocument();
    fireEvent.click(view(/^Running/));
    await waitFor(() => expect(titles()).toEqual(['Task one']));
    expect(screen.getByRole('checkbox', { name: 'Select Task one' })).not.toBeChecked();
  });

  /** Two are deleted, of which one is refused, and the list that opens after that is held. */
  async function halfDone() {
    await open([adminSandbox('one'), adminSandbox('two')]);
    vi.mocked(deleteAdminSandbox).mockImplementation(async (id) => {
      if (id === 'two') throw new APIError('CONFLICT', 'Changed meanwhile', 409);
      return adminSandboxDetail(id, { deletion_state: 'pending' });
    });
    const all = deferred<Answer>();
    list.mockImplementation((filters) =>
      filters?.state === 'all' ? all.promise : Promise.resolve(answer(filters)),
    );
    tick('Select Task one');
    tick('Select Task two');
    fireEvent.click(screen.getByRole('button', { name: 'Archive and delete' }));
    await waitFor(() => expect(yes()).not.toBeNull());
    fireEvent.click(yes()!);
    await screen.findByText('1 of 2 sandboxes accepted.');
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    return all;
  }

  it('waits with the ticked rows while others are read in their place', async () => {
    const all = await halfDone();
    expect(screen.getByRole('table')).toHaveAttribute('aria-busy', 'true');
    const stop = within(bar()!).getByRole('button', { name: 'Stop' });
    expect(stop).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(stop);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await act(async () => all.resolve(answer({ state: 'all' })));
    expect(screen.getByRole('checkbox', { name: 'Select Task two' })).toBeChecked();
    fireEvent.click(within(bar()!).getByRole('button', { name: 'Stop' }));
    expect(screen.getByRole('dialog', { name: 'Stop this sandbox?' })).toBeInTheDocument();
  });

  it('forgets the ticked rows once a notice stands in their place', async () => {
    const all = await halfDone();
    await act(async () => all.reject(new APIError('SERVER_ERROR', 'boom', 500)));
    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(bar()).not.toBeInTheDocument();
  });

  it('gives the focus back to what asked, or to the box for all rows once the bar has gone', async () => {
    await open([adminSandbox('one'), adminSandbox('two')]);
    tick('Select Task one');
    const ask = within(bar()!).getByRole('button', { name: 'Stop' });
    ask.focus();
    fireEvent.click(ask);
    await waitFor(() => expect(yes()).not.toBeNull());
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(ask).toHaveFocus();
    fireEvent.click(ask);
    await waitFor(() => expect(yes()).not.toBeNull());
    fireEvent.click(yes()!);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(bar()).not.toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Select all' })).toHaveFocus();
    await waitFor(() => expect(screen.getByRole('table')).not.toHaveAttribute('aria-busy'));
    expect(screen.getByRole('checkbox', { name: 'Select all' })).toHaveFocus();
  });

  it('ends a read that began before the change, whose late answer is not shown', async () => {
    await open();
    const old = deferred<Answer>();
    list.mockReturnValueOnce(old.promise);
    refresh();
    const signal = list.mock.lastCall![1];
    menu('Task one', 'Stop');
    await waitFor(() => expect(yes()).not.toBeNull());
    fleet = [adminSandbox('one', { state: 'stopping' })];
    fireEvent.click(yes()!);
    await waitFor(() => expect(row('Task one')).toHaveTextContent('Stopping'));
    expect(signal?.aborted).toBe(true);
    await act(async () => old.resolve(page([adminSandbox('one')])));
    expect(row('Task one')).toHaveTextContent('Stopping');
  });

  it('shows no private row once the question finds that access is lost', async () => {
    await open();
    vi.mocked(getAdminSandbox).mockRejectedValue(new APIError('FORBIDDEN', 'no', 403));
    menu('Task one', 'Archive and delete');
    await screen.findByText('Sandboxes across users are visible to admins only.');
    expect(screen.queryByText('Task one')).not.toBeInTheDocument();
  });
});
