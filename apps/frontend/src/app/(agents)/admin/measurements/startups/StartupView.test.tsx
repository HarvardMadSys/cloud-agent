// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { APIError } from '@/lib/utils/errors';

vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: () => new Promise(() => {}),
}));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin-1' } } }),
}));
vi.mock('next/navigation', async () =>
  (await import('../../searchParamsTestFixtures')).navigationMock(),
);
vi.mock('@/lib/api/adminStartups', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminStartups')>()),
  getAdminStartupSummary: vi.fn(),
  getAdminStartups: vi.fn(),
}));
vi.mock('@/lib/api/adminRuns', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminRuns')>()),
  getAdminAttemptStages: vi.fn(),
}));
// Every one of the profiler's reads, of which this view makes none.
vi.mock('@/lib/api/adminMeasurements', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminMeasurements')>()),
  listProfilingRuns: vi.fn(),
  listMeasurements: vi.fn(),
  summarizeProfilingRun: vi.fn(),
  getMeasurement: vi.fn(),
  getMeasurementWriterStatus: vi.fn(),
  getProfilingControl: vi.fn(),
}));
vi.mock('@/lib/api/compute', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/compute')>()),
  getComputeServers: vi.fn(),
}));

import {
  getMeasurement,
  getMeasurementWriterStatus,
  getProfilingControl,
  listMeasurements,
  listProfilingRuns,
  summarizeProfilingRun,
} from '@/lib/api/adminMeasurements';
import { getAdminAttemptStages } from '@/lib/api/adminRuns';
import { getAdminStartups, getAdminStartupSummary } from '@/lib/api/adminStartups';
import { getComputeServers, type ComputeServerSnapshot } from '@/lib/api/compute';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { serverHost, serversNamed } from '@/test/compute';
import { deferred } from '@/test/deferred';
import { inTimeZone } from '@/test/timeZone';

import { openAbout } from '../../aboutTestFixtures';
import { followAddressBar } from '../../searchParamsTestFixtures';
import AdminMeasurementsPage from '../page';
import {
  noStartups,
  startupGroup,
  startupOf,
  startupPage,
  startupStage,
  startupSummary,
  startupTrajectory,
  stageSpan,
  TOTALS,
} from './startupTestFixtures';

inTimeZone('America/New_York');

const listed = vi.mocked(getAdminStartups);
const counted = vi.mocked(getAdminStartupSummary);
const DAY = 86_400_000;

beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState(null, '', '/admin/measurements');
  followAddressBar();
  counted.mockResolvedValue(startupSummary());
  listed.mockResolvedValue(startupPage());
  vi.mocked(getAdminAttemptStages).mockImplementation(async (_job, attempt) =>
    startupTrajectory(attempt),
  );
  vi.mocked(getComputeServers).mockResolvedValue({
    allocations: [],
    hosts: [
      serverHost('runner-a', 'active', { physical_host: 'atlas' }),
      serverHost('runner-b', 'active'),
    ],
  } as Partial<ComputeServerSnapshot> as ComputeServerSnapshot);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const section = async (name: string) =>
  (await screen.findByRole('heading', { name, level: 2 })).closest('section')!;
const table = (name: string) => screen.findByRole('table', { name });
const view = (name: string) =>
  within(screen.getByRole('group', { name: 'Views' })).getByRole('button', { name });
const query = () => window.location.search;
/** The rows of a table, each as the text of its cells. */
const cells = (of: HTMLElement) =>
  [...of.querySelectorAll('tbody tr')].map((row) =>
    [...row.querySelectorAll('th, td')].map((cell) => cell.textContent!),
  );
async function open(address = '') {
  if (address) window.history.replaceState(null, '', `/admin/measurements?${address}`);
  render(<AdminMeasurementsPage />);
  await act(async () => {});
}
const figures = () => document.querySelector<HTMLElement>('dl[aria-label="Startups"]')!;
/** A figure of the four: its name, what it is and the note under it. */
const figure = (label: string) =>
  within(figures()).getByText(label, { selector: 'dt' }).parentElement!;

describe('the view Startup', () => {
  it('is what the page opens with, and reads nothing of the profiler', async () => {
    await open();
    await table('Startups');
    expect(view('Startup')).toHaveAttribute('aria-pressed', 'true');
    for (const read of [
      listProfilingRuns,
      listMeasurements,
      summarizeProfilingRun,
      getMeasurement,
      getMeasurementWriterStatus,
      getProfilingControl,
    ])
      expect(read).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: /Turn on|Turn off/ })).toBeNull();
    // One read for the figures, the groups and the stages, and one for the list.
    expect(counted).toHaveBeenCalledTimes(1);
    expect(listed).toHaveBeenCalledTimes(1);
  });

  it('names a server by the name it was given, in the list, the drawer and the filter', async () => {
    vi.mocked(getComputeServers).mockResolvedValue(serversNamed({ 'runner-a': 'oak' }));
    await open();
    const rows = await table('Startups');
    const [name] = await within(rows).findAllByTitle('oak · host ID runner-a');
    // Of runner-b nothing else is known than what its machine calls itself.
    for (const other of within(rows).getAllByText('atlas'))
      expect(other).toHaveAttribute('title', 'atlas · host ID runner-b');
    const servers = screen.getByRole('combobox', { name: 'Server' });
    expect(optionNames(servers)).toEqual(['All servers', 'oak']);
    fireEvent.click(name.closest('tr')!);
    expect(
      await within(await screen.findByRole('dialog')).findByRole('link', { name: 'oak' }),
    ).toHaveAttribute('href', '/admin/servers/runner-a');
  });

  it('asks for the last seven days, and for the period that is chosen', async () => {
    await open();
    await table('Startups');
    const length = () => {
      const { since, until } = counted.mock.lastCall![0];
      return (Date.parse(until!) - Date.parse(since!)) / DAY;
    };
    expect(length()).toBe(7);
    chooseOption(screen.getByRole('combobox', { name: 'Period' }), 'Last 30 days');
    await waitFor(() => expect(query()).toBe('?days=30'));
    expect(length()).toBe(30);
    expect(listed.mock.lastCall![0]).toMatchObject({
      since: expect.any(String),
      until: expect.any(String),
    });
  });

  it('says how many there were, how long they took and how many did not finish', async () => {
    await open();
    await table('Startups');
    expect(figure('Startups')).toHaveTextContent('1,644');
    expect(figure('Median')).toHaveTextContent('439 msShortest 180 ms');
    expect(figure('95th percentile')).toHaveTextContent('8.24 sLongest 41.20 s');
    // Failed, stopped, cut off and under way.
    expect(figure('Not finished')).toHaveTextContent('132 more never started');
    expect(openAbout('Measurements')).toHaveTextContent(
      'Medians, percentiles, the shortest and the longest are of the startups that ended well.',
    );
  });

  it('says how many of those that did not finish failed', async () => {
    counted.mockResolvedValue(startupSummary({ never_started: 0 }));
    await open();
    await table('Startups');
    expect(figure('Not finished')).toHaveTextContent('135 failed');
    expect(within(figure('Not finished')).getByText('5 failed')).toHaveAttribute(
      'title',
      '5 failed, 4 stopped, 3 cut off, 1 still under way',
    );
    cleanup();
    const startups = { ...TOTALS, failed: 0 };
    counted.mockResolvedValue(startupSummary({ never_started: 0, startups }));
    await open('days=30');
    await table('Startups');
    expect(figure('Not finished')).toHaveTextContent('8Cut short or under way');
  });

  it('shows a length that nothing gave as missing', async () => {
    const none = { min_ms: null, p50_ms: null, p95_ms: null, max_ms: null };
    counted.mockResolvedValue(
      startupSummary({
        startups: { ...TOTALS, ...none, count: 2, done: 0, failed: 2 },
        groups: [startupGroup({ count: 2, failed: 2, ...none })],
        stages: [startupStage('claim', [2, null, null], { failed: 2 })],
      }),
    );
    await open();
    await table('Startups');
    for (const label of ['Median', '95th percentile'])
      expect(figure(label).textContent!.replace('95th percentile', '')).not.toMatch(/\d/);
    const [group] = cells(await table('Startups by path and agent'));
    expect(group.slice(-4).join('')).not.toMatch(/\d/);
    const [stage] = cells(await table('Stages'));
    expect(stage.slice(-2).join('')).not.toMatch(/\d/);
  });

  it('says since when startups are recorded where the period begins before', async () => {
    counted.mockResolvedValue(startupSummary({ recorded_since: '2026-12-27T12:00:00Z' }));
    await open();
    await table('Startups');
    const since = within(figure('Startups')).getByText(/^Since 27 Dec( 2026)?$/);
    expect(since.title).toMatch(/^Recorded since [^]+\nNothing is known of the turns before\.$/);
  });

  it.each([
    ['no turn started', noStartups(), 'No turn started in the last 7 days.'],
    [
      'nothing is recorded yet',
      noStartups({ recorded_since: null }),
      'No startup has been recorded yet. Every turn records its own.',
    ],
  ])('says so where %s, in place of figures of nothing', async (_when, summary, words) => {
    counted.mockResolvedValue(summary);
    listed.mockResolvedValue(startupPage({ startups: [] }));
    await open();
    expect(await screen.findByText(words)).toBeVisible();
    for (const name of ['Startups', 'Startups by path and agent', 'Stages'])
      expect(screen.queryByRole('table', { name })).toBeNull();
    expect(screen.queryByText('0')).toBeNull();
  });

  it('says of how many startups the stages are, where they are not of all', async () => {
    counted.mockResolvedValue(startupSummary({ stages_one_in: 12 }));
    await open();
    expect(await section('Stages')).toHaveTextContent('From one in 12 startups');
    expect(document.body.textContent).not.toMatch(/[≈≥~]/);
  });

  it('says nothing of a sample where the stages are of all', async () => {
    await open();
    expect(await section('Stages')).not.toHaveTextContent('one in');
  });

  it('shows the Sandbox Manager’s stages inside the runner’s, and adds nothing up', async () => {
    await open();
    const stages = await table('Stages');
    fireEvent.click(screen.getByRole('button', { name: 'Show all 17 stages' }));
    const names = cells(stages).map(([name]) => name);
    const at = names.findIndex((name) => name!.startsWith('Getting the sandbox'));
    expect(names.slice(at + 1, at + 4)).toEqual([
      expect.stringContaining('Setting network rules · Sandbox Manager'),
      expect.stringContaining('Creating the container · Sandbox Manager'),
      expect.stringContaining('Starting the container · Sandbox Manager'),
    ]);
    // One that this release does not know.
    expect(names).toContainEqual(expect.stringContaining('a_newer_stage'));
    expect(within(stages).queryByText(/total|share/i)).toBeNull();
    const about = openAbout('Stages');
    expect(about).toHaveTextContent('they do not add up to the whole startup');
    expect(about).toHaveTextContent('Half of the stages were faster than the median');
    expect(openAbout('By path and agent')).toHaveTextContent(
      'Half of the startups were faster than the median',
    );
  });

  it('narrows the stages and the list to a group that is pressed, and back', async () => {
    await open('state=failed');
    const groups = await table('Startups by path and agent');
    await table('Startups');
    counted.mockResolvedValue(
      startupSummary({ stages: [startupStage('clone', [86, 1_910, 9_420])] }),
    );
    fireEvent.click(
      within(groups).getByRole('button', { name: 'Live sandbox reused, Codex 0.98.0' }),
    );
    const group = {
      runtime: 'codex',
      runtime_version: '0.98.0',
      execution_profile: 'untrusted-kata-v1',
      path: 'reuse_live',
    };
    await waitFor(() => expect(listed.mock.lastCall![0]).toMatchObject(group));
    expect(listed.mock.lastCall![0].state).toBeUndefined();
    expect(counted.mock.lastCall![0]).toMatchObject(group);
    expect(query()).toBe('?agent=codex&version=0.98.0&profile=untrusted-kata-v1&path=reuse_live');
    const stages = await section('Stages');
    expect(within(stages).getByRole('heading', { name: 'Stages' })).toHaveFocus();
    expect(stages).toHaveTextContent('Live sandbox reused · Codex 0.98.0');
    await waitFor(() => expect(cells(within(stages).getByRole('table'))).toHaveLength(1));
    // The groups are still those of the period, with the pressed one marked.
    expect(cells(groups)).toHaveLength(5);
    const clear = within(stages).getByRole('button', { name: 'Clear filters' });
    clear.focus();
    fireEvent.click(clear);
    await waitFor(() => expect(query()).toBe(''));
    expect(clear).not.toBeInTheDocument();
    expect(within(stages).getByRole('heading', { name: 'Stages' })).toHaveFocus();
  });

  it('selects by name what was not recorded', async () => {
    await open();
    const groups = await table('Startups by path and agent');
    fireEvent.click(within(groups).getByRole('button', { name: /^Path not recorded/ }));
    await waitFor(() => expect(listed.mock.lastCall![0]).toMatchObject({ path: 'unknown' }));
  });

  it('holds all of the page to a server', async () => {
    await open();
    await table('Startups');
    const servers = screen.getByRole('combobox', { name: 'Server' });
    expect(optionNames(servers)).toEqual(['All servers', 'atlas', 'runner-b']);
    chooseOption(servers, 'runner-b');
    await waitFor(() => expect(counted.mock.lastCall![0]).toMatchObject({ host: 'runner-b' }));
    expect(listed.mock.lastCall![0]).toMatchObject({ host: 'runner-b' });
    expect(query()).toBe('?server=runner-b');
  });

  it('keeps the list to how the startups stand, and counts those that did not end well', async () => {
    await open();
    await table('Startups');
    const views = within(await section('Startups')).getByRole('group', { name: 'Show' });
    expect(
      within(views)
        .getAllByRole('button')
        .map((view) => view.textContent),
    ).toEqual(['All', 'Under way 1', 'Done', 'Failed 5', 'Stopped 4', 'Cut off 3']);
    fireEvent.click(within(views).getByRole('button', { name: /^Cut off/ }));
    await waitFor(() => expect(listed.mock.lastCall![0]).toMatchObject({ state: 'lost' }));
    expect(query()).toBe('?state=lost');
    expect(counted).toHaveBeenCalledTimes(1);
  });

  it('names what each run did, and gives no length to one without an end', async () => {
    await open();
    const rows = cells(await table('Startups'));
    expect(rows[0].join('|')).toContain('Path not recorded');
    expect(rows[0][1]).not.toMatch(/\d/);
    expect(rows[0][2]).toBe('Under way');
    expect(rows[1][0]).toContain('New sandboxClaude Code 2.1.0 · Turn 3');
    expect(rows[1][1]).toBe('6.93 s');
    expect(rows[4][2]).toBe('Cut off');
    expect(rows[5][0]).toContain('Codex 0.98.0 · Turn 3, run 2');
    expect(rows[6][3]).toBe('No server');
    expect(rows[7][0]).toContain('a_newer_pathClaude Code version not recorded');
  });

  it('names no two rows alike', async () => {
    await open();
    const list = await table('Startups');
    const names = within(list)
      .getAllByRole('button')
      .map((row) => row.getAttribute('aria-label')!);
    expect(new Set(names).size).toBe(names.length);
    // By its time, as the row shows it.
    const [second] = cells(list).slice(1);
    expect(names[1]).toBe(`New sandbox, Claude Code 2.1.0, Turn 3, ${second.at(-1)}`);
  });

  it('goes on past a page that found none, and says that it looked', async () => {
    listed.mockResolvedValue(startupPage({ startups: [], next_cursor: 'cursor-1' }));
    await open('state=lost');
    const list = await section('Startups');
    expect(await within(list).findByText(/^None among the newest turns/)).toBeVisible();
    listed.mockResolvedValue(startupPage({ startups: [startupOf(90)], next_cursor: 'cursor-2' }));
    fireEvent.click(within(list).getByRole('button', { name: 'Show more startups' }));
    await waitFor(() => expect(cells(within(list).getByRole('table'))).toHaveLength(1));
    // The cursor holds the window of the first page.
    expect(listed.mock.lastCall![0]).toEqual(
      expect.objectContaining({ cursor: 'cursor-1', state: 'lost' }),
    );
    expect(listed.mock.lastCall![0]).not.toHaveProperty('since');
    listed.mockResolvedValue(startupPage({ startups: [], next_cursor: null }));
    fireEvent.click(within(list).getByRole('button', { name: 'Show more startups' }));
    await waitFor(() =>
      expect(within(list).queryByRole('button', { name: 'Show more startups' })).toBeNull(),
    );
    expect(cells(within(list).getByRole('table'))).toHaveLength(1);
  });

  it('offers shorter periods where there are too many startups to add up', async () => {
    counted.mockResolvedValueOnce(null);
    await open('days=90');
    expect(await screen.findByRole('status', { name: '' })).toHaveTextContent(
      'This period has too many startups to add up. Choose a shorter one.',
    );
    expect(screen.queryByRole('heading', { name: 'Stages' })).toBeNull();
    // The list reads page by page, so it has them all the same.
    expect(await table('Startups')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Last year' })).toBeNull();
    const shorter = screen.getByRole('button', { name: 'Last 30 days' });
    shorter.focus();
    fireEvent.click(shorter);
    await waitFor(() => expect(query()).toBe('?days=30'));
    expect(await table('Stages')).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Measurements' })).toHaveFocus();
  });

  it('says that the figures could not be read, and shows the list all the same', async () => {
    counted.mockRejectedValue(new APIError('SERVER_ERROR', 'boom', 500));
    await open();
    expect(await screen.findByText('How turns started could not be read.')).toBeVisible();
    expect(await table('Startups')).toBeVisible();
    counted.mockResolvedValue(startupSummary());
    const again = screen.getByRole('button', { name: 'Try again' });
    again.focus();
    fireEvent.click(again);
    expect(await table('Stages')).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Measurements' })).toHaveFocus();
  });

  it('keeps what it showed when Refresh fails, and says so', async () => {
    await open();
    await table('Startups');
    counted.mockRejectedValue(new APIError('SERVER_ERROR', 'boom', 500));
    listed.mockRejectedValue(new APIError('SERVER_ERROR', 'boom', 500));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    // The figures and the list are read apart, so one of the two can say so before the other.
    await waitFor(() =>
      expect(screen.getAllByText(/^Could not refresh\. Showing \d\d:\d\d\.$/)).toHaveLength(2),
    );
    expect(figure('Startups')).toHaveTextContent('1,644');
    expect(await table('Startups')).toBeVisible();
  });

  it('says so where the stages of a group are the ones that could not be read again', async () => {
    await open('path=new_group');
    const rows = cells(await table('Stages'));
    counted.mockImplementation(async ({ path }) => {
      if (path) throw new APIError('SERVER_ERROR', 'boom', 500);
      return startupSummary();
    });
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    const stages = await section('Stages');
    expect(await within(stages).findByText(/^Could not refresh\./)).toBeVisible();
    expect(screen.getAllByText(/^Could not refresh\./)).toHaveLength(1);
    expect(cells(within(stages).getByRole('table'))).toEqual(rows);
    counted.mockResolvedValue(
      startupSummary({ stages: [startupStage('clone', [86, 1_910, 9_420])] }),
    );
    fireEvent.click(within(stages).getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(cells(within(stages).getByRole('table'))).toHaveLength(1));
    expect(within(stages).queryByText(/^Could not refresh\./)).toBeNull();
  });

  it('says that administrator access is needed once it is gone', async () => {
    listed.mockRejectedValue(new APIError('INVALID_TOKEN', 'no', 403));
    await open();
    expect(await screen.findByText('Admin access required')).toBeVisible();
  });

  it('has filters for what the startups of the period have', async () => {
    await open('version=0.90.0');
    await table('Startups');
    fireEvent.click(screen.getByRole('button', { name: /^Filters?/ }));
    expect(optionNames(screen.getByRole('combobox', { name: 'Agent version' }))).toEqual([
      'Any version',
      '2.1.0',
      '0.98.0',
      '0.90.0',
    ]);
  });
});

describe('one startup', () => {
  it('opens in the drawer with what the list knows, and reads its stages', async () => {
    await open();
    const list = await table('Startups');
    fireEvent.click(
      within(list).getAllByRole('button', {
        name: /^New sandbox, Claude Code 2\.1\.0, Turn 3, /,
      })[0],
    );
    const drawer = screen.getByRole('dialog', { name: 'Startup · new sandbox' });
    expect(drawer).toHaveTextContent('Duration6.93 s');
    expect(drawer).toHaveTextContent('ContainerCreated');
    expect(drawer).toHaveTextContent('WorkspacePrepared');
    expect(within(drawer).getByRole('link', { name: 'ajob_2' })).toHaveAttribute(
      'href',
      '/admin/runs/ajob_2',
    );
    expect(await within(drawer).findByRole('table', { name: 'Where the time went' })).toBeVisible();
    expect(getAdminAttemptStages).toHaveBeenCalledWith('ajob_2', 2, expect.anything());
    expect(listed).toHaveBeenCalledTimes(1);
    expect(query()).toBe('?startup=2');
  });

  it('gives its stages no share of the whole and no sum', async () => {
    await open('startup=2');
    const timeline = await screen.findByRole('table', { name: 'Where the time went' });
    expect(
      within(timeline)
        .getAllByRole('columnheader')
        .map((head) => head.textContent),
    ).toEqual(['Stage', 'Duration']);
    expect(within(timeline).queryByText('Total')).toBeNull();
    expect(timeline).toHaveTextContent('Whole startup');
    expect(timeline).not.toHaveTextContent('%');
  });

  it('shows how one stands now that was under way when the list was read', async () => {
    const now = deferred<ReturnType<typeof startupPage>>();
    listed.mockImplementation(({ attempt_id }) =>
      attempt_id === undefined ? Promise.resolve(startupPage()) : now.promise,
    );
    await open('startup=1');
    const drawer = await screen.findByRole('dialog', { name: 'Startup' });
    await waitFor(() => expect(getAdminAttemptStages).toHaveBeenCalled());
    await act(async () => {});
    // Its stages are of now, and what is above them is not yet.
    expect(drawer).toHaveTextContent('ResultUnder way');
    expect(within(drawer).queryByRole('table')).toBeNull();
    await act(async () => now.resolve(startupPage({ startups: [startupOf(1)] })));
    expect(drawer).toHaveAccessibleName('Startup · new sandbox');
    expect(drawer).toHaveTextContent('Duration6.93 s');
    expect(drawer).toHaveTextContent('ResultDone');
    expect(await within(drawer).findByRole('table')).toHaveTextContent('Whole startup6.93 s');
  });

  describe('that is under way', () => {
    const seconds = (count: number) => act(async () => vi.advanceTimersByTimeAsync(count * 1_000));
    /** What a read of the one startup and one of its stages are answered. */
    function answer(state: 'open' | 'done', stages = state) {
      const isOpen = state === 'open';
      const row = startupOf(1, isOpen ? { state, duration_ms: null, path: null } : {});
      listed.mockImplementation(async ({ attempt_id }) =>
        attempt_id === undefined ? startupPage() : startupPage({ startups: [row] }),
      );
      const startup = stageSpan(1, 'startup', [0, null], { parent: 0, state: 'open' });
      vi.mocked(getAdminAttemptStages).mockResolvedValue(
        stages === 'done' ? startupTrajectory(1) : startupTrajectory(1, [startup], 'running'),
      );
    }
    const reads = () =>
      listed.mock.calls.length + vi.mocked(getAdminAttemptStages).mock.calls.length;
    beforeEach(() => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      answer('open');
    });
    afterEach(() => {
      vi.useRealTimers();
    });

    it('is read again with its stages until it has ended', async () => {
      await open('startup=1');
      const drawer = await screen.findByRole('dialog', { name: 'Startup' });
      expect(await within(drawer).findByRole('table')).toHaveTextContent('Under way');
      answer('done');
      await seconds(5);
      expect(drawer).toHaveTextContent('ResultDone');
      expect(within(drawer).getByRole('table')).toHaveTextContent('Whole startup6.93 s');
      const asked = reads();
      await seconds(20);
      expect(reads()).toBe(asked);
    });

    it('is read again where its stages were read just before its end', async () => {
      await open('startup=1');
      const drawer = await screen.findByRole('dialog', { name: 'Startup' });
      answer('done', 'open');
      await seconds(5);
      expect(drawer).toHaveTextContent('ResultDone');
      answer('done');
      await seconds(5);
      expect(within(drawer).getByRole('table')).toHaveTextContent('Whole startup6.93 s');
    });
  });

  it('is found by itself where a link names one that the list does not have', async () => {
    listed.mockImplementation(async ({ attempt_id }) =>
      startupPage({ startups: attempt_id === 700 ? [startupOf(700)] : [] }),
    );
    await open('startup=700');
    const drawer = await screen.findByRole('dialog', { name: 'Startup · new sandbox' });
    expect(within(drawer).getByRole('link', { name: 'ajob_700' })).toBeVisible();
    expect(await within(drawer).findByRole('table', { name: 'Where the time went' })).toBeVisible();
  });

  it('shows its stages under what is known of it, whichever is read first', async () => {
    const row = deferred<ReturnType<typeof startupPage>>();
    listed.mockReturnValue(row.promise);
    await open('turn=ajob_2&startup=2');
    const drawer = await screen.findByRole('dialog', { name: 'Startup' });
    await waitFor(() => expect(getAdminAttemptStages).toHaveBeenCalledTimes(1));
    await act(async () => {});
    expect(within(drawer).queryByRole('table')).toBeNull();
    expect(within(drawer).getByRole('status')).toHaveTextContent('Loading the startup…');
    await act(async () => row.resolve(startupPage()));
    expect(drawer).toHaveTextContent('Duration6.93 s');
    expect(within(drawer).getByRole('table', { name: 'Where the time went' })).toBeVisible();
    expect(within(drawer).queryByText('Loading the startup…')).toBeNull();
  });

  it('shows its stages also where the rest of it could not be read', async () => {
    listed.mockRejectedValue(new APIError('list_failed', 'boom', 500));
    await open('turn=ajob_2&startup=2');
    const drawer = await screen.findByRole('dialog', { name: 'Startup' });
    expect(await within(drawer).findByText('boom')).toBeVisible();
    expect(within(drawer).getByRole('table', { name: 'Where the time went' })).toBeVisible();
  });

  it('gives the focus to the heading of the list when that has no row', async () => {
    listed.mockResolvedValue(startupPage({ startups: [] }));
    await open('startup=700');
    const drawer = await screen.findByRole('dialog');
    fireEvent.click(within(drawer).getByRole('button', { name: 'Close' }));
    const list = await section('Startups');
    await waitFor(() =>
      expect(within(list).getByRole('heading', { name: 'Startups' })).toHaveFocus(),
    );
  });

  it('says that none was recorded for a run without one', async () => {
    listed.mockResolvedValue(startupPage({ startups: [] }));
    await open('turn=ajob_1&startup=9');
    const drawer = await screen.findByRole('dialog', { name: 'Startup' });
    expect(await within(drawer).findByText('No startup was recorded for this run.')).toBeVisible();
    expect(within(drawer).queryByText('Loading the startup…')).toBeNull();
  });

  it('says only that for a run that there is not', async () => {
    listed.mockResolvedValue(startupPage({ startups: [] }));
    const own = deferred<ReturnType<typeof startupPage>>();
    listed.mockImplementation(({ attempt_id }) =>
      attempt_id === undefined ? Promise.resolve(startupPage({ startups: [] })) : own.promise,
    );
    vi.mocked(getAdminAttemptStages).mockRejectedValue(
      new APIError('NOT_FOUND', 'Run execution not found.', 404),
    );
    await open('turn=ajob_1&startup=9');
    const drawer = await screen.findByRole('dialog', { name: 'Startup' });
    await waitFor(() => expect(getAdminAttemptStages).toHaveBeenCalled());
    await act(async () => {});
    expect(drawer).not.toHaveTextContent('Run execution not found.');
    await act(async () => own.resolve(startupPage({ startups: [] })));
    expect(within(drawer).getByText('No startup was recorded for this run.')).toBeVisible();
    expect(drawer).not.toHaveTextContent('Run execution not found.');
    expect(within(drawer).queryByRole('button', { name: /Retry|Try again/ })).toBeNull();
  });

  it('says that its stages could not be read, and reads them again', async () => {
    vi.mocked(getAdminAttemptStages).mockRejectedValueOnce(
      new APIError('list_failed', 'boom', 500),
    );
    await open('startup=2');
    const drawer = await screen.findByRole('dialog');
    expect(await within(drawer).findByText('boom')).toBeVisible();
    fireEvent.click(within(drawer).getByRole('button', { name: /Retry|Try again/ }));
    expect(await within(drawer).findByRole('table')).toBeVisible();
  });

  it.each([
    ['running', 'Under way'],
    ['superseded', 'Cut off'],
  ])(
    'shows one that has not ended without a length, in a run that is %s',
    async (run, standing) => {
      vi.mocked(getAdminAttemptStages).mockResolvedValue(
        startupTrajectory(
          1,
          [
            stageSpan(1, 'startup', [0, null], { parent: 0, state: 'open' }),
            stageSpan(2, 'claim', [0, 30]),
            stageSpan(3, 'supervisor_acquire', [30, null], { state: 'open' }),
          ],
          run,
        ),
      );
      await open('startup=1');
      const [whole, claim, sandbox] = cells(
        await screen.findByRole('table', { name: 'Where the time went' }),
      );
      expect(whole[0]).toContain(standing);
      expect(whole[1]).not.toMatch(/\d/);
      expect(claim[1]).toBe('30 ms');
      expect(sandbox[0]).toContain(standing);
      expect(sandbox[1]).not.toMatch(/\d/);
    },
  );
});

describe('a link to the startups of a turn', () => {
  it('lists them from any time, without figures of a period', async () => {
    await open('turn=ajob_1');
    const list = await section('Startups');
    await within(list).findByRole('table');
    expect(listed.mock.lastCall![0]).toMatchObject({ job_id: 'ajob_1' });
    expect(listed.mock.lastCall![0].since).toBeUndefined();
    expect(counted).not.toHaveBeenCalled();
    expect(within(list).getByText('From any time')).toBeVisible();
    expect(screen.queryByRole('combobox', { name: 'Period' })).toBeNull();
    fireEvent.click(within(list).getByRole('button', { name: 'Remove the filter Turn' }));
    await waitFor(() => expect(query()).toBe(''));
    expect(await table('Stages')).toBeVisible();
  });

  it('has filters for what those have, and not for what the last days had', async () => {
    listed.mockResolvedValue(
      startupPage({
        startups: [
          startupOf(1, { runtime: 'codex', runtime_version: '0.98.0', path: 'reuse_live' }),
          startupOf(2, { path: null }),
        ],
      }),
    );
    await open('task=thread_1');
    await table('Startups');
    fireEvent.click(screen.getByRole('button', { name: /^Filters?/ }));
    const offered = (name: string) => optionNames(screen.getByRole('combobox', { name }));
    expect(offered('Path')).toEqual(['Any path', 'Live sandbox reused', 'Path not recorded']);
    expect(offered('Agent version')).toEqual(['Any version', '2.1.0', '0.98.0']);
  });
});

describe('the two views', () => {
  beforeEach(() => {
    vi.mocked(listProfilingRuns).mockResolvedValue({ runs: [], count: 0, limit: 50 });
    vi.mocked(listMeasurements).mockResolvedValue({
      measurements: [],
      count: 0,
      limit: 50,
      next_cursor: null,
    });
    vi.mocked(getProfilingControl).mockReturnValue(new Promise(() => {}));
    vi.mocked(getMeasurementWriterStatus).mockReturnValue(new Promise(() => {}));
  });

  it('keep what each was left with, under one address', async () => {
    await open('days=30&path=new_group');
    await table('Stages');
    fireEvent.click(view('Terminals and files'));
    await waitFor(() => expect(query()).toBe('?view=samples'));
    expect(await screen.findByRole('heading', { name: 'Samples' })).toBeVisible();
    expect(listProfilingRuns).toHaveBeenCalled();
    expect(screen.queryByRole('heading', { name: 'Stages' })).toBeNull();
    fireEvent.click(view('Startup'));
    await waitFor(() => expect(query()).toBe('?days=30&path=new_group'));
    expect(await table('Stages')).toBeVisible();
  });

  it('read nothing for an address that neither knows, and lead on', async () => {
    await open('host=runner-a');
    expect(screen.getByText(/Unsupported filter: host\. Nothing was read\./)).toBeVisible();
    expect(counted).not.toHaveBeenCalled();
    expect(listed).not.toHaveBeenCalled();
    expect(query()).toBe('?host=runner-a');
    expect(screen.getByRole('link', { name: 'Show all startups' })).toHaveAttribute(
      'href',
      '/admin/measurements',
    );
  });
});

it('draws the figures of the last period until those of the next have come', async () => {
  await open();
  await table('Startups');
  const next = deferred<ReturnType<typeof startupSummary>>();
  counted.mockReturnValue(next.promise);
  chooseOption(screen.getByRole('combobox', { name: 'Period' }), 'Last 30 days');
  await waitFor(() => expect(query()).toBe('?days=30'));
  expect(figure('Startups')).toHaveTextContent('1,644');
  expect(figures()).toHaveAttribute('aria-busy', 'true');
  await act(async () => next.resolve(startupSummary({ startups: { ...TOTALS, count: 7_020 } })));
  expect(figure('Startups')).toHaveTextContent('7,020');
});
