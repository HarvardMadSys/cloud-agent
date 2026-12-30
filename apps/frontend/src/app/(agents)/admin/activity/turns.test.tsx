// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// Setup notices have their own tests; this page uses a configured deployment.
vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: async () => ({
    pages: [],
    documents: {},
    setup: { required: false, groups: [], bootstrap_missing: [] },
  }),
}));

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useSyncExternalStore } from 'react';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import { expectReady } from '@/test/heldRequest';
import { holdFrames } from '@/test/heldFrames';
import type { AgentAccessApi } from '@/lib/api/session';
import type { AdminRun, AdminRunsPage } from '@/lib/api/adminRuns';
import { APIError } from '@/lib/utils/errors';

// Activity's Turns, opened the way a link opens it. The
// applied window comes from the URL, so a usage deep link can open this list
// on exactly the cohort it was aggregated from. The store notifies its
// subscribers, which is how a real URL change re-renders the mounted page.
const auth = vi.hoisted(() => ({ access: undefined as AgentAccessApi | undefined, id: 'admin-1' }));
const search = vi.hoisted(() => {
  const listeners = new Set<() => void>();
  return {
    value: '',
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    read: () => search.value,
    set(next: string) {
      search.value = next;
      for (const listener of listeners) listener();
    },
  };
});
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: auth.id, role: 'admin', agent_access: auth.access } } }),
}));
vi.mock('@/components/providers/AuthProvider', async () => {
  const actual = await vi.importActual<typeof import('@/components/providers/AuthProvider')>(
    '@/components/providers/AuthProvider',
  );
  return { ...actual };
});
// The user filter names the applied user through the account search.
vi.mock('@/lib/api/accounts', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/accounts')>()),
  listAccounts: vi.fn(async () => ({ accounts: [], total: 0 })),
}));
const router = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock('next/navigation', () => ({
  useRouter: () => router,
  useParams: () => ({}),
  useSearchParams: () => {
    const query = useSyncExternalStore(search.subscribe, search.read);
    return new URLSearchParams(query ? `level=turns&${query}` : 'level=turns');
  },
}));
vi.mock('@/lib/api/adminRuns', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminRuns')>()),
  getAdminRuns: vi.fn(),
  getAdminRunCounts: vi.fn(() => new Promise(() => {})),
}));
vi.mock('@/lib/api/adminConversations', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminConversations')>()),
  getAdminConversations: vi.fn(),
}));

import { getAdminRunCounts, getAdminRuns } from '@/lib/api/adminRuns';
import { getAdminConversations } from '@/lib/api/adminConversations';
import { getComputeServers } from '@/lib/api/compute';
import { openAbout } from '../aboutTestFixtures';
import ActivityPage from './page';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { setBrowserNumberLocale } from '@/test/browserNumberLocale';
import { deferred } from '@/test/deferred';
import { inYear } from '@/test/inYear';
import { serverHost, serversNamed } from '@/test/compute';
import { setPageHidden } from '@/test/pageVisibility';
import { fakePollTimers } from '@/test/pollTimers';

inYear(2026);

function run(overrides: Partial<AdminRun> = {}): AdminRun {
  return {
    id: 'job-1',
    title: 'Inspect parser',
    thread_id: 'thread-1',
    turn_no: 2,
    user_id: 'other-user',
    repo: 'org/repo',
    project_name: null,
    project_repositories: [],
    runtime: 'claude-code',
    model: 'model-a',
    reasoning_effort: null,
    execution_profile: 'untrusted-kata-v1',
    state: 'succeeded',
    created_at: '2026-09-10T08:00:00Z',
    updated_at: '2026-09-10T08:02:00Z',
    hosts: ['host-a'],
    physical_hosts: ['host-a'],
    tool_calls: 1,
    resource_summary: null,
    ...overrides,
  };
}

function page(runs = [run()], next: string | null = null): AdminRunsPage {
  return { runs, next_cursor: next, since: '2026-09-03T08:00:00Z', until: '2026-09-10T08:00:00Z' };
}

const queryRow = (runId: string) => document.querySelector<HTMLElement>(`[data-row="${runId}"]`);

/** A value is asserted inside its row: elsewhere it would also pass for a stale one. */
function row(runId: string): HTMLElement {
  const found = queryRow(runId);
  expect(found).not.toBeNull();
  return found!;
}
const findRow = (runId: string) => waitFor(() => row(runId));

/** Presses a view, such as Failed. */
const show = (view: string) => fireEvent.click(screen.getByRole('button', { name: view }));

/** Holds the list to a value in the panel behind Filter. */
function filterBy(label: string, option: string) {
  fireEvent.click(screen.getByRole('button', { name: /^Filter/ }));
  chooseOption(
    within(screen.getByRole('dialog', { name: 'Filter' })).getByLabelText(label),
    option,
  );
  fireEvent.click(screen.getByRole('button', { name: /^Filter/ }));
}

beforeEach(() => {
  vi.clearAllMocks();
  search.value = '';
  auth.access = { allowed: true, permissions: ['agent.use', 'agent.admin'] };
  auth.id = 'admin-1';
  vi.mocked(getAdminRuns).mockResolvedValue(page());
});
afterEach(cleanup);

describe('the turns of Activity', () => {
  it('draws a long page a screenful first, in a table of full length', async () => {
    const runs = Array.from({ length: 50 }, (_, index) =>
      run({ id: `job-${index}`, title: `Task ${index}`, turn_no: index }),
    );
    vi.mocked(getAdminRuns).mockResolvedValue(page(runs));
    const nextFrame = holdFrames();
    render(<ActivityPage />);
    await findRow('job-0');
    const drawn = () => screen.queryAllByRole('link', { name: /^Task \d+$/ }).length;
    expect(drawn()).toBe(20);
    const inTable = screen.getAllByRole('row');
    expect(inTable).toHaveLength(51);
    while (drawn() < 50) await nextFrame();
    expect(screen.getAllByRole('row')).toEqual(inTable);
  });

  it('keeps how long ago each turn started right by itself', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    onTestFinished(() => void vi.useRealTimers());
    vi.setSystemTime(new Date('2026-09-10T08:05:00Z'));
    render(<ActivityPage />);
    await findRow('job-1');
    expect(row('job-1')).toHaveTextContent('5m ago');
    vi.setSystemTime(new Date('2026-09-10T09:00:00Z'));
    await act(async () => vi.advanceTimersByTime(1_000));
    expect(row('job-1')).toHaveTextContent('1h ago');
    expect(getAdminRuns).toHaveBeenCalledTimes(1);
  });

  it('displays physical hosts and counts machines instead of runner deployments', async () => {
    vi.mocked(getAdminRuns).mockResolvedValue(
      page([run({ hosts: ['gpu-box', 'gpu-box-kata'], physical_hosts: ['gpu-box'] })]),
    );
    render(<ActivityPage />);
    await findRow('job-1');
    // The server's name, as the Servers page gives it; its host IDs on hover.
    expect(screen.getByTitle('gpu-box · host ID gpu-box-kata')).toHaveTextContent('gpu-box');
    expect(screen.queryByText('gpu-box-kata')).not.toBeInTheDocument();
  });

  it('says a turn has no title, and why, instead of leaving a gap', async () => {
    vi.mocked(getAdminRuns).mockResolvedValue(page([run({ title: null })]));
    render(<ActivityPage />);
    await findRow('job-1');
    expect(within(row('job-1')).getByText('Untitled')).toHaveAttribute(
      'title',
      expect.stringContaining('never one taken from the prompt'),
    );
  });

  it('can be held to a user, an agent or a server, and names what it is held to', async () => {
    vi.mocked(getAdminRuns).mockResolvedValue(
      page([run(), run({ id: 'job-2', user_id: 'second-user', runtime: 'codex' })]),
    );
    render(<ActivityPage />);
    await findRow('job-1');
    vi.mocked(getAdminRuns).mockResolvedValue(page());
    filterBy('User', 'other-user');
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(2));
    expect(vi.mocked(getAdminRuns).mock.lastCall![0]).toMatchObject({ user_id: 'other-user' });
    expect(new URLSearchParams(window.location.search).get('user_id')).toBe('other-user');
    await waitFor(() => expect(queryRow('job-2')).toBeNull());

    // The agents seen before are still offered, by their names.
    filterBy('Agent', 'Codex');
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(3));
    expect(vi.mocked(getAdminRuns).mock.lastCall![0]).toMatchObject({
      user_id: 'other-user',
      runtime: 'codex',
    });
    fireEvent.click(screen.getByRole('button', { name: /^Remove.*User/ }));
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(4));
    const last = vi.mocked(getAdminRuns).mock.lastCall![0];
    expect([last.user_id, last.runtime]).toEqual([undefined, 'codex']);
  });

  it('is held to what is chosen in the menu of a row, and freed there again', async () => {
    render(<ActivityPage />);
    await findRow('job-1');
    const menu = () => {
      fireEvent.click(within(row('job-1')).getByRole('button', { name: /^Actions for Inspect/ }));
      return screen.getAllByRole('menuitem').map((item) => item.textContent);
    };
    const choose = (name: string) => fireEvent.click(screen.getByRole('menuitem', { name }));
    expect(menu()).toEqual([
      'Show only this user',
      'Show only this agent',
      'Show only this server',
      'Open user',
      'Open task',
      'Open server',
    ]);
    choose('Show only this server');
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(2));
    expect(vi.mocked(getAdminRuns).mock.lastCall![0]).toMatchObject({ host: 'host-a' });
    expect(router.push).not.toHaveBeenCalled();
    expect(menu()).toContain('Show every server');
    choose('Show only this user');
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(3));
    menu();
    choose('Show every server');
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(4));
    const last = vi.mocked(getAdminRuns).mock.lastCall![0];
    expect([last.user_id, last.host]).toEqual(['other-user', undefined]);
  });

  it('opens the task, the user and each server of a turn from its menu', async () => {
    vi.mocked(getAdminRuns).mockResolvedValue(page([run({ hosts: ['host-a', 'host-b'] })]));
    render(<ActivityPage />);
    await findRow('job-1');
    fireEvent.click(screen.getByRole('button', { name: /^Actions for Inspect/ }));
    for (const [name, path] of [
      ['Open user', '/admin/users/other-user'],
      ['Open task', '/admin/sessions/thread-1'],
      ['Open host-b', '/admin/servers/host-b'],
    ]) {
      const href = screen.getByRole('menuitem', { name }).getAttribute('href')!;
      expect(href.split('?')[0]).toBe(path);
    }
  });

  it('says what each turn used, and what was not measured', async () => {
    const measured = { status: 'available', reason_codes: [] } as const;
    const resource_summary = {
      state: 'final',
      observed_through_ms: 130_000,
      cpu_usec: 18_200_000,
      cpu: measured,
      memory_peak_bytes: 1_288_490_189,
      memory: measured,
      storage_io: measured,
    } as unknown as AdminRun['resource_summary'];
    vi.mocked(getAdminRuns).mockResolvedValue(page([run({ resource_summary }), run({ id: 'b' })]));
    render(<ActivityPage />);
    await findRow('job-1');
    const used = within(row('job-1')).getByTitle(/^CPU time: 18\.2 CPU-s Peak memory: 1\.2 GiB/);
    expect(used).toHaveTextContent('18.2 CPU-s1.2 GiB');
    expect(within(row('b')).getByText('Not collected')).toBeInTheDocument();
    // Nothing but this says it without a mouse.
    expect(openAbout('Activity')).toHaveTextContent(/the whole turn and the most memory/);
  });

  it('counts tool calls in English, as the page is, in a German browser', async () => {
    setBrowserNumberLocale('de-DE');
    vi.mocked(getAdminRuns).mockResolvedValue(page([run({ tool_calls: 1_234 })]));
    render(<ActivityPage />);
    await findRow('job-1');
    expect(within(row('job-1')).getByRole('cell', { name: '1,234' })).toBeInTheDocument();
  });

  it('names every machine a turn ran on', async () => {
    vi.mocked(getAdminRuns).mockResolvedValue(
      page([
        run({ hosts: ['runner-a', 'runner-b', 'runner-c'], physical_hosts: ['box-a', 'box-b'] }),
      ]),
    );
    render(<ActivityPage />);
    await findRow('job-1');
    expect(
      screen.getByTitle('box-a, box-b · host IDs runner-a, runner-b, runner-c'),
    ).toHaveTextContent('box-a, box-b');
  });

  it('names a server as the Servers page does, in its row and its menu', async () => {
    vi.mocked(getComputeServers).mockResolvedValue(serversNamed({ 'runner-a': 'oak' }));
    onTestFinished(() => void vi.mocked(getComputeServers).mockReset());
    vi.mocked(getAdminRuns).mockResolvedValue(
      page([
        run({ hosts: ['runner-a'], physical_hosts: ['machine-runner-a'] }),
        // The Servers page has only one of its two.
        run({ id: 'job-2', hosts: ['gone', 'runner-a'], physical_hosts: ['box', 'machine'] }),
      ]),
    );
    render(<ActivityPage />);
    expect(await screen.findByTitle('oak · host ID runner-a')).toHaveTextContent('oak');
    expect(row('job-1')).not.toHaveTextContent('machine');
    expect(within(row('job-2')).getByText('gone, oak')).toHaveAttribute(
      'title',
      'gone, oak · host ID runner-a',
    );
    fireEvent.click(within(row('job-2')).getByRole('button', { name: /^Actions for/ }));
    expect(screen.getByRole('menuitem', { name: 'Open oak' })).toHaveAttribute(
      'href',
      '/admin/servers/runner-a',
    );
    expect(screen.getByRole('menuitem', { name: 'Open gone' })).toBeInTheDocument();
  });

  it('can be held to a server that was added by hand, by the name that its machine reported', async () => {
    const hosts = ['compute-7', 'compute-8', 'compute-9'].map((host, at) =>
      serverHost(host, 'online', { physical_host: at === 0 ? 'box' : 'kettle' }),
    );
    vi.mocked(getComputeServers).mockResolvedValue({ ...serversNamed({}), hosts });
    onTestFinished(() => void vi.mocked(getComputeServers).mockReset());
    render(<ActivityPage />);
    await act(async () => {});
    fireEvent.click(screen.getByRole('button', { name: /^Filter/ }));
    const panel = within(screen.getByRole('dialog', { name: 'Filter' }));
    // Two hosts of one machine are told apart.
    expect(optionNames(panel.getByLabelText('Server'))).toEqual([
      'Any server',
      'box',
      'kettle · compute-8',
      'kettle · compute-9',
    ]);
    chooseOption(panel.getByLabelText('Server'), 'box');
    fireEvent.click(screen.getByRole('button', { name: /^Filter/ }));
    await waitFor(() =>
      expect(vi.mocked(getAdminRuns).mock.lastCall![0]).toMatchObject({ host: 'compute-7' }),
    );
    expect(screen.getByRole('button', { name: /^Remove.*Server/ }).parentElement).toHaveTextContent(
      'box',
    );
  });

  it('opens on the turns of the last seven days, newest first', async () => {
    render(<ActivityPage />);
    await findRow('job-1');
    expect(within(row('job-1')).getByRole('link', { name: 'Inspect parser' })).toHaveAttribute(
      'href',
      '/admin/runs/job-1',
    );
    expect(row('job-1')).toHaveTextContent('Turn 2 · repo');
    // Turns, not tasks: nothing is read of those.
    expect(screen.getByRole('button', { name: 'Turns', pressed: true })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Tasks', pressed: false })).toBeInTheDocument();
    expect(getAdminConversations).not.toHaveBeenCalled();
    const filters = vi.mocked(getAdminRuns).mock.calls[0][0];
    expect(Date.parse(filters.until!) - Date.parse(filters.since!)).toBe(7 * 86_400_000);
    expect(screen.getByLabelText('Period')).toHaveTextContent('Last 7 days');
    expect(screen.getByRole('button', { name: 'All', pressed: true })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }));
    expect(optionNames(screen.getByLabelText('Result'))).toEqual([
      'Any result',
      'Waiting',
      'Running',
      'Done',
      'Failed',
      'Cancelled',
    ]);
  });

  it('honours an absolute window and identities from a usage deep link', async () => {
    search.value =
      'since=2026-09-01T00:00:00.000Z&until=2026-09-08T00:00:00.000Z&model=model-a&user_id=owner-one';
    vi.mocked(getAdminRuns).mockResolvedValue(page());
    render(<ActivityPage />);
    await findRow('job-1');
    expect(getAdminConversations).not.toHaveBeenCalled();
    // The linked window replaces the seven-day default, and the identities the
    // usage row was grouped by travel with it.
    expect(vi.mocked(getAdminRuns).mock.calls[0][0]).toMatchObject({
      since: '2026-09-01T00:00:00.000Z',
      until: '2026-09-08T00:00:00.000Z',
      model: 'model-a',
      user_id: 'owner-one',
    });
    // The control names the window that is applied, in the UTC days that Usage draws.
    expect(screen.getByLabelText('Period')).toHaveTextContent('1 Sep to 7 Sep');
    expect(screen.getByRole('button', { name: /^Remove.*User/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Remove.*Model/ })).toBeInTheDocument();
  });

  it('keeps a linked window on Refresh instead of drifting with the clock', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    try {
      vi.setSystemTime(new Date('2026-09-10T08:00:00Z'));
      search.value = 'since=2026-09-01T00:00:00.000Z&until=2026-09-08T00:00:00.000Z';
      vi.mocked(getAdminRuns).mockResolvedValue(page());
      render(<ActivityPage />);
      await findRow('job-1');
      // The result row can render one effect before the child reports that
      // loading finished to the parent toolbar. Clicking during that gap is
      // correctly ignored because Refresh is still disabled.
      const refresh = screen.getByRole('button', { name: 'Refresh' });
      await waitFor(() => expectReady(refresh));
      vi.setSystemTime(new Date('2026-09-10T09:00:00Z'));
      fireEvent.click(refresh);
      await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(2));
      expect(vi.mocked(getAdminRuns).mock.lastCall![0]).toMatchObject({
        since: '2026-09-01T00:00:00.000Z',
        until: '2026-09-08T00:00:00.000Z',
      });
    } finally {
      vi.useRealTimers();
    }
  });

  it('refreshes a window that has aged, at its own length', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    try {
      vi.setSystemTime(new Date('2026-09-10T08:00:00Z'));
      vi.mocked(getAdminRuns).mockResolvedValue(page());
      render(<ActivityPage />);
      await findRow('job-1');

      vi.setSystemTime(new Date('2026-09-10T08:06:00Z'));
      show('Failed');
      await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(2));
      expect(screen.getByLabelText('Period')).toHaveTextContent('Last 7 days');

      const refresh = screen.getByRole('button', { name: 'Refresh' });
      await waitFor(() => expectReady(refresh));
      fireEvent.click(refresh);
      await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(3));
      const filters = vi.mocked(getAdminRuns).mock.lastCall![0];
      // The same seven-day window, re-anchored at the current time.
      expect(Date.parse(filters.until!) - Date.parse(filters.since!)).toBe(7 * 86_400_000);
      expect(filters.until).toBe('2026-09-10T08:06:00.000Z');
      expect(filters.state).toBe('failed');
    } finally {
      vi.useRealTimers();
    }
  });

  it('follows a URL that changes while the list stays mounted', async () => {
    render(<ActivityPage />);
    await findRow('job-1');
    expect(vi.mocked(getAdminRuns).mock.calls[0][0].model).toBeUndefined();

    search.set('since=2026-08-01T00:00:00.000Z&until=2026-08-08T00:00:00.000Z&model=model-a');
    await act(async () => {});
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(2));
    expect(vi.mocked(getAdminRuns).mock.calls[1][0]).toMatchObject({
      since: '2026-08-01T00:00:00.000Z',
      until: '2026-08-08T00:00:00.000Z',
      model: 'model-a',
    });
  });

  it('reports an unusable link instead of answering for every run', async () => {
    // An inverted window is a broken link, not an empty selection. Falling back
    // to the default window would answer a question nobody asked.
    search.value = 'since=2026-09-08T00:00:00.000Z&until=2026-09-01T00:00:00.000Z';
    render(<ActivityPage />);
    await screen.findByRole('alert');
    expect(screen.getByText(/empty or inverted window/)).toBeInTheDocument();
    expect(getAdminRuns).not.toHaveBeenCalled();
  });

  it('reports a link naming a filter this list cannot express', async () => {
    search.value = 'since=2026-09-01T00:00:00.000Z&until=2026-09-08T00:00:00.000Z&foo=bar';
    render(<ActivityPage />);
    await screen.findByRole('alert');
    expect(screen.getByText(/Unsupported filter: foo/)).toBeInTheDocument();
    expect(getAdminRuns).not.toHaveBeenCalled();
  });

  it('keeps a one-day linked window when Status changes', async () => {
    // The Created control names the window that is applied, so changing a
    // non-time filter cannot re-derive seven days from a stale preset.
    search.value = 'since=2026-09-09T00:00:00.000Z&until=2026-09-10T00:00:00.000Z';
    vi.mocked(getAdminRuns).mockResolvedValue(page());
    render(<ActivityPage />);
    await findRow('job-1');
    expect(screen.getByLabelText('Period')).toHaveTextContent(/^9 Sep$/);
    show('Failed');
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(2));
    expect(vi.mocked(getAdminRuns).mock.lastCall![0]).toMatchObject({
      since: '2026-09-09T00:00:00.000Z',
      until: '2026-09-10T00:00:00.000Z',
      state: 'failed',
    });
  });

  it('applies filters and paginates with the same window, filter scope and state badge', async () => {
    render(<ActivityPage />);
    await findRow('job-1');
    vi.mocked(getAdminRuns)
      .mockResolvedValueOnce(page([run({ state: 'queued' })], 'group-cursor'))
      .mockResolvedValueOnce(page([run({ id: 'job-2', title: 'Second run', state: 'queued' })]));
    filterBy('Result', 'Waiting');
    fireEvent.click(await screen.findByRole('button', { name: 'Show more turns' }));
    await findRow('job-2');

    expect(vi.mocked(getAdminRuns).mock.calls[1][0]).toEqual(
      expect.objectContaining({ state: 'queued' }),
    );
    expect(getAdminRuns).toHaveBeenLastCalledWith(
      expect.objectContaining({
        state: 'queued',
        cursor: 'group-cursor',
        since: page().since,
        until: page().until,
      }),
      expect.any(AbortSignal),
    );
    expect(row('job-1')).toBeInTheDocument();
    // Each turn names its own session, on its own row.
    expect(within(row('job-2')).getByText('Second run')).toBeInTheDocument();
    const table = within(screen.getByRole('table'));
    expect(table.getAllByText('Waiting', { selector: 'td *' })).toHaveLength(2);
  });

  it('applies Created and Status immediately and replaces previously paged rows', async () => {
    vi.mocked(getAdminRuns)
      .mockResolvedValueOnce(page([run()], 'cursor-2'))
      .mockResolvedValueOnce(page([run({ id: 'job-2' })]))
      .mockResolvedValueOnce(page([run({ id: 'job-30-days' })]))
      .mockResolvedValueOnce(page([run({ id: 'job-failed', state: 'failed' })]));
    render(<ActivityPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Show more turns' }));
    await findRow('job-2');

    chooseOption(screen.getByLabelText('Period'), 'Last 30 days');
    await findRow('job-30-days');
    const timeFilters = vi.mocked(getAdminRuns).mock.lastCall![0];
    expect(Date.parse(timeFilters.until!) - Date.parse(timeFilters.since!)).toBe(30 * 86_400_000);
    expect(timeFilters.cursor).toBeUndefined();
    expect(queryRow('job-1')).toBeNull();
    expect(queryRow('job-2')).toBeNull();

    show('Failed');
    await findRow('job-failed');
    const statusFilters = vi.mocked(getAdminRuns).mock.lastCall![0];
    expect(statusFilters.state).toBe('failed');
    expect(Date.parse(statusFilters.until!) - Date.parse(statusFilters.since!)).toBe(
      30 * 86_400_000,
    );
    expect(statusFilters.cursor).toBeUndefined();
    expect(queryRow('job-30-days')).toBeNull();
    expect(getAdminRuns).toHaveBeenCalledTimes(4);
  });

  it('refreshes the time window while preserving Status and replacing previously paged rows', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    try {
      vi.setSystemTime(new Date('2026-09-10T08:00:00Z'));
      vi.mocked(getAdminRuns)
        .mockResolvedValueOnce(page())
        .mockResolvedValueOnce(page([run({ state: 'failed' })], 'cursor-2'))
        .mockResolvedValueOnce(page([run({ id: 'job-2', state: 'failed' })]))
        .mockResolvedValueOnce(page([run({ id: 'refreshed-run', state: 'failed' })]));
      render(<ActivityPage />);
      await findRow('job-1');
      show('Failed');
      fireEvent.click(await screen.findByRole('button', { name: 'Show more turns' }));
      await findRow('job-2');

      vi.setSystemTime(new Date('2026-09-10T09:00:00Z'));
      fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
      await findRow('refreshed-run');
      const filters = vi.mocked(getAdminRuns).mock.lastCall![0];
      expect(filters.since).toBe('2026-09-03T09:00:00.000Z');
      expect(filters.until).toBe('2026-09-10T09:00:00.000Z');
      expect(filters.state).toBe('failed');
      expect(filters.cursor).toBeUndefined();
      expect(screen.getByRole('button', { name: 'Failed', pressed: true })).toBeInTheDocument();
      expect(queryRow('job-1')).toBeNull();
      expect(queryRow('job-2')).toBeNull();
      expect(getAdminRuns).toHaveBeenCalledTimes(4);
    } finally {
      vi.useRealTimers();
    }
  });

  it('ignores an old response when the filters change', async () => {
    const pending = deferred<AdminRunsPage>();
    vi.mocked(getAdminRuns)
      .mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce(page([run({ id: 'current-match' })]));
    render(<ActivityPage />);
    chooseOption(screen.getByLabelText('Period'), 'Last 30 days');
    await findRow('current-match');
    await act(async () => pending.resolve(page([run({ id: 'stale-match' })])));
    expect(queryRow('stale-match')).toBeNull();
    expect(row('current-match')).toBeInTheDocument();
  });

  it('ignores a late pagination response after Status changes the filter scope', async () => {
    const pending = deferred<AdminRunsPage>();
    vi.mocked(getAdminRuns)
      .mockResolvedValueOnce(page([run()], 'old-cursor'))
      .mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce(page([run({ id: 'current-match', state: 'failed' })]));
    render(<ActivityPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Show more turns' }));
    show('Failed');
    await findRow('current-match');
    expect(vi.mocked(getAdminRuns).mock.calls[1][1]?.aborted).toBe(true);
    expect(vi.mocked(getAdminRuns).mock.lastCall![0].cursor).toBeUndefined();

    await act(async () =>
      pending.resolve(page([run({ id: 'stale-match' })], 'another-old-cursor')),
    );
    expect(queryRow('job-1')).toBeNull();
    expect(queryRow('stale-match')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Show more turns' })).not.toBeInTheDocument();
    expect(row('current-match')).toBeInTheDocument();
  });

  it('clears retained cross-user rows when a later page rejects revoked access', async () => {
    vi.mocked(getAdminRuns)
      .mockResolvedValueOnce(page([run()], 'more'))
      .mockRejectedValueOnce(new APIError('FORBIDDEN', 'Admin permission revoked', 403));
    render(<ActivityPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Show more turns' }));
    await screen.findByText('Admin access required');
    expect(queryRow('job-1')).toBeNull();
  });
});

describe('while a turn goes on', () => {
  beforeEach(fakePollTimers);
  afterEach(() => {
    setPageHidden(false);
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });
  const pass = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));
  const running = run({ id: 'live', state: 'running' });

  it('reads the list again until it is over, and then its count', async () => {
    vi.mocked(getAdminRuns).mockResolvedValue(page([running, run()]));
    render(<ActivityPage />);
    await findRow('live');
    const asked = vi.mocked(getAdminRuns).mock.lastCall![0];
    const opened = row('live');
    const counts = vi.mocked(getAdminRunCounts).mock.calls.length;
    await pass(10_000);
    expect(getAdminRuns).toHaveBeenCalledTimes(2);
    expect(vi.mocked(getAdminRuns).mock.lastCall![0]).toEqual(asked);
    expect(getAdminRunCounts).toHaveBeenCalledTimes(counts);

    vi.mocked(getAdminRuns).mockResolvedValue(page([{ ...running, state: 'failed' }, run()]));
    await pass(10_000);
    expect(row('live')).not.toHaveTextContent('running');
    expect(row('live')).toHaveTextContent('failed');
    expect(row('live')).toBe(opened);
    expect(getAdminRunCounts).toHaveBeenCalledTimes(counts + 1);
    await pass(60_000);
    expect(getAdminRuns).toHaveBeenCalledTimes(3);
  });

  it('reads the count again also where a second read, after one that failed, says that it is over', async () => {
    vi.mocked(getAdminRuns).mockResolvedValueOnce(page([running]));
    render(<ActivityPage />);
    await findRow('live');
    const counts = vi.mocked(getAdminRunCounts).mock.calls.length;
    vi.mocked(getAdminRuns).mockRejectedValueOnce(new Error('Gateway down'));
    vi.mocked(getAdminRuns).mockResolvedValue(page([{ ...running, state: 'failed' }]));
    await pass(10_000);
    expect(row('live')).toHaveTextContent('failed');
    expect(getAdminRunCounts).toHaveBeenCalledTimes(counts + 1);
    await pass(60_000);
    expect(getAdminRuns).toHaveBeenCalledTimes(3);
  });

  it('reads more than ten pages less often, and all of them', async () => {
    vi.mocked(getAdminRuns).mockImplementation(async ({ cursor }) => {
      const at = Number(cursor ?? 0);
      return page([run({ id: `job-${at}`, state: 'running' })], at < 10 ? `${at + 1}` : null);
    });
    render(<ActivityPage />);
    await findRow('job-0');
    for (let at = 1; at <= 10; at += 1) {
      fireEvent.click(screen.getByRole('button', { name: 'Show more turns' }));
      await findRow(`job-${at}`);
    }
    const before = vi.mocked(getAdminRuns).mock.calls.length;
    await pass(19_000);
    expect(getAdminRuns).toHaveBeenCalledTimes(before);
    await pass(1_000);
    expect(getAdminRuns).toHaveBeenCalledTimes(before + 11);
  });

  it('reads nothing while the page is hidden', async () => {
    vi.mocked(getAdminRuns).mockResolvedValue(page([run({ state: 'queued' })]));
    render(<ActivityPage />);
    await findRow('job-1');
    act(() => setPageHidden(true));
    await pass(60_000);
    expect(getAdminRuns).toHaveBeenCalledTimes(1);
    act(() => setPageHidden(false));
    await pass(0);
    expect(getAdminRuns).toHaveBeenCalledTimes(2);
  });

  it('leaves the filters, the pages, the menu and Refresh as they are', async () => {
    search.value = 'state=running&days=7';
    vi.mocked(getAdminRuns).mockImplementation(async ({ cursor }) =>
      cursor ? page([run({ id: 'older', state: 'running' })]) : page([running], 'c1'),
    );
    render(<ActivityPage />);
    await findRow('live');
    fireEvent.click(screen.getByRole('button', { name: 'Show more turns' }));
    await findRow('older');
    fireEvent.click(within(row('older')).getByRole('button', { name: /^Actions for/ }));
    const before = vi.mocked(getAdminRuns).mock.calls.length;
    await pass(10_000);
    const asked = vi
      .mocked(getAdminRuns)
      .mock.calls.slice(before)
      .map(([filters]) => filters);
    expect(asked).toEqual([
      expect.objectContaining({ state: 'running' }),
      expect.objectContaining({ state: 'running', cursor: 'c1' }),
    ]);
    expect(row('older')).toHaveTextContent('running');
    expect(screen.getByRole('menu')).toBeInTheDocument();
  });

  it('says that the rows are old while they cannot be read, and no longer once they are', async () => {
    vi.mocked(getAdminRuns).mockResolvedValue(page([running]));
    render(<ActivityPage />);
    await findRow('live');
    vi.mocked(getAdminRuns).mockRejectedValue(new Error('Gateway down'));
    await pass(10_000);
    expect(screen.getByText(/Gateway down/)).toBeInTheDocument();
    expect(row('live')).toBeInTheDocument();
    vi.mocked(getAdminRuns).mockResolvedValue(page([running]));
    await pass(10_000);
    expect(screen.queryByText(/Gateway down/)).not.toBeInTheDocument();
  });
});

describe('when the turns were created', () => {
  const link = 'since=2026-09-03T08:00:00Z&until=2026-09-10T08:00:00Z';
  const chart = () => screen.findByRole('listbox', { name: 'Turns by time created' });

  beforeEach(() => {
    search.value = `${link}&state=failed&user_id=ada`;
    vi.mocked(getAdminRuns).mockResolvedValue(page());
    vi.mocked(getAdminRunCounts).mockResolvedValue({
      since: '2026-09-03T08:00:00Z',
      until: '2026-09-10T08:00:00Z',
      step_hours: 6,
      counts: [
        { since: '2026-09-05T12:00:00Z', turns: 42, failed: 3 },
        { since: '2026-09-06T00:00:00Z', turns: 8, failed: 0 },
      ],
    });
  });

  it('is counted for the rows in the list, whatever their result', async () => {
    render(<ActivityPage />);
    const columns = within(await chart()).getAllByRole('option');
    expect(columns).toHaveLength(29);
    expect(await chart()).toHaveAccessibleDescription('50 turns, 3 failed');
    expect(vi.mocked(getAdminRunCounts).mock.lastCall![0]).toEqual({
      since: '2026-09-03T08:00:00Z',
      until: '2026-09-10T08:00:00Z',
      user_id: 'ada',
      step_hours: 6,
    });
    expect(columns[9]).toHaveAccessibleName('5 Sep, 12:00 to 18:00 UTC, 42 turns, 3 failed');
    expect(columns[8]).toHaveAccessibleName('5 Sep, 06:00 to 12:00 UTC, 0 turns, none failed');
    const section = screen.getByRole('region', { name: 'By time created' });
    expect(section).toHaveTextContent('50 turns · 3 failed');
  });

  it('holds the list to the hours pressed until they are pressed again', async () => {
    render(<ActivityPage />);
    await findRow('job-1');
    const column = within(await chart()).getByRole('option', { name: /^5 Sep, 12:00/ });
    fireEvent.click(column);
    expect(column).toHaveAttribute('aria-selected', 'true');
    await waitFor(() =>
      expect(vi.mocked(getAdminRuns).mock.lastCall![0]).toMatchObject({
        since: '2026-09-05T12:00:00.000Z',
        until: '2026-09-05T18:00:00.000Z',
        state: 'failed',
        user_id: 'ada',
      }),
    );
    expect(screen.getByText('5 Sep, 12:00 to 18:00 UTC')).toBeInTheDocument();
    // The chart keeps its period.
    expect(getAdminRunCounts).toHaveBeenCalledTimes(1);
    fireEvent.click(column);
    expect(column).toHaveAttribute('aria-selected', 'false');
    expect(screen.queryByText('5 Sep, 12:00 to 18:00 UTC')).not.toBeInTheDocument();
  });

  it('is one stop for the keyboard, and arrows and Enter do the rest', async () => {
    render(<ActivityPage />);
    const plot = await chart();
    expect(plot).toHaveAttribute('aria-orientation', 'horizontal');
    act(() => plot.focus());
    const now = () => document.getElementById(plot.getAttribute('aria-activedescendant')!);
    fireEvent.keyDown(plot, { key: 'ArrowLeft' });
    expect(now()).toHaveAccessibleName(/^10 Sep, 00:00/);
    fireEvent.keyDown(plot, { key: 'Home' });
    fireEvent.keyDown(plot, { key: 'ArrowRight' });
    expect(now()).toHaveAccessibleName(/^3 Sep, 12:00/);
    fireEvent.keyDown(plot, { key: 'Enter' });
    expect(now()).toHaveAttribute('aria-selected', 'true');
  });

  it('says so when it cannot be read, and leaves the list as it is', async () => {
    vi.mocked(getAdminRunCounts).mockRejectedValueOnce(new APIError('INTERNAL', 'down', 500));
    render(<ActivityPage />);
    await findRow('job-1');
    expect(await screen.findByText('The times could not be read.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await chart()).toBeInTheDocument();
  });

  it('reads out the hours of an address that no one column stands for', async () => {
    // Half of what one column holds, as after a press where there was more room.
    search.value = `${link}&from=2026-09-05T12:00:00Z&to=2026-09-06T06:00:00Z`;
    render(<ActivityPage />);
    await chart();
    expect(screen.getByRole('region', { name: 'By time created' })).toHaveTextContent(
      '5 Sep to 6 Sep UTC · 50 turns · 3 failed',
    );
  });

  it('counts nothing for hours outside its period', async () => {
    search.value = `${link}&from=2026-08-05T12:00:00Z&to=2026-08-05T18:00:00Z`;
    render(<ActivityPage />);
    await chart();
    const section = screen.getByRole('region', { name: 'By time created' });
    expect(section).toHaveTextContent('5 Aug, 12:00 to 18:00 UTC');
    expect(section).not.toHaveTextContent(/turns ·|No turns/);
  });

  it('keeps the rows of its newest hours through a Refresh', async () => {
    search.value = 'level=turns&days=7';
    render(<ActivityPage />);
    await findRow('job-1');
    const latest = () => within(screen.getByRole('listbox')).getAllByRole('option').at(-1)!;
    await chart();
    fireEvent.click(latest());
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(2));
    await findRow('job-1');
    vi.mocked(getAdminRuns).mockRejectedValueOnce(new APIError('INTERNAL', 'down', 500));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(3));
    await findRow('job-1');
  });

  it('marks counts that a Refresh could not renew', async () => {
    render(<ActivityPage />);
    await chart();
    vi.mocked(getAdminRunCounts).mockRejectedValueOnce(new APIError('INTERNAL', 'down', 500));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(await screen.findByText(/^Could not refresh/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(screen.queryByText(/^Could not refresh/)).not.toBeInTheDocument());
  });
});
