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
import { useSyncExternalStore } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AccountEntry } from '@/lib/api/accounts';
import type {
  AdminUsage,
  AdminUsageAggregate,
  AdminUsageBreakdown,
  AdminUsageFilters,
  AdminUsageProvidedCost,
} from '@/lib/api/adminUsage';
import type { AgentAccessApi } from '@/lib/api/session';
import { APIError } from '@/lib/utils/errors';

const auth = vi.hoisted(() => ({ access: undefined as AgentAccessApi | undefined, id: 'admin-1' }));
// A reactive stand-in for the router: setting ``value`` notifies subscribers,
// which is how a real URL change re-renders the mounted page.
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
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(useSyncExternalStore(search.subscribe, search.read)),
}));
vi.mock('@/lib/api/adminUsage', () => ({ getAdminUsage: vi.fn() }));
vi.mock('@/lib/saveFile', () => ({ saveFile: vi.fn() }));

import { lookupAccounts } from '@/lib/api/accountLookup';
import { getAdminUsage } from '@/lib/api/adminUsage';
import { saveFile } from '@/lib/saveFile';
import AdminUsagePageComponent from './page';
import { chooseOption } from '@/components/ui/__tests__/select';

const DAY_MS = 86_400_000;

function aggregate(overrides: Partial<AdminUsageAggregate> = {}): AdminUsageAggregate {
  return {
    run_count: 4,
    attempt_count: 4,
    totals: {
      calls: null,
      tokens_in: 40_086,
      tokens_out: 413,
      cache_read: 19_712,
      cache_write: null,
      reasoning: null,
      spent_usd: null,
    },
    unknown_rows: {
      tokens_in: 0,
      tokens_out: 0,
      cache_read: 0,
      cache_write: 2,
      reasoning: 4,
      spent_usd: 4,
    },
    estimated_calls: 0,
    oldest_queried_at: '2026-09-09T10:01:00Z',
    runs_with_snapshot: 4,
    missing_attempts: 0,
    status_counts: { available: 4, partial: 0, pending: 0, unavailable: 0 },
    active_runs: 0,
    refreshing_runs: 0,
    ...overrides,
  };
}

function reporting(input: number, overrides: Partial<AdminUsageAggregate> = {}) {
  return aggregate({ totals: { ...aggregate().totals!, tokens_in: input }, ...overrides });
}

function breakdown(
  groups: { key: string | null; usage?: AdminUsageAggregate }[],
  other: AdminUsageAggregate | null = null,
  groupCount?: number,
): AdminUsageBreakdown {
  return {
    // The API reports how many groups exist before the first twenty are taken,
    // so a remainder row means the total is larger than what is shown.
    group_count: groupCount ?? groups.length,
    groups: groups.map((group) => ({ key: group.key, usage: group.usage ?? aggregate() })),
    other: other ? { key: null, usage: other } : null,
  };
}

function usage(overrides: Partial<AdminUsage> = {}): AdminUsage {
  return {
    schema_version: 2,
    source: 'runtime_reported',
    finalized: false,
    selection: {
      since: '2026-09-03T00:00:00Z',
      until: '2026-09-10T00:00:00Z',
      time_basis: 'job_created_at',
      day_timezone: 'UTC',
      model_basis: 'job_configured_model',
      user_id: null,
      model: null,
      runtime: null,
      repo: null,
    },
    generated_at: '2026-09-10T00:00:05Z',
    summary: aggregate(),
    days: [
      {
        date: '2026-09-03',
        since: '2026-09-03T00:00:00Z',
        until: '2026-09-04T00:00:00Z',
        usage: aggregate(),
      },
      {
        date: '2026-09-04',
        since: '2026-09-04T00:00:00Z',
        until: '2026-09-04T09:00:00Z',
        usage: aggregate({ run_count: 0, attempt_count: 0, totals: null, runs_with_snapshot: 0 }),
      },
    ],
    by_user: breakdown([
      { key: 'owner-one', usage: reporting(30_000, { run_count: 3 }) },
      { key: 'owner-two', usage: reporting(10_086, { run_count: 1 }) },
    ]),
    by_model: breakdown(
      [
        { key: 'model-a', usage: reporting(32_000, { run_count: 2 }) },
        { key: null, usage: aggregate({ run_count: 1, totals: null, runs_with_snapshot: 0 }) },
      ],
      reporting(8_086, { run_count: 1 }),
      22,
    ),
    accounts: {},
    provided_cost: null,
    ...overrides,
  };
}

/**
 * The selections the page read, without the comparison reads: a comparison
 * ends exactly where the selection it belongs to starts.
 */
function reads(): AdminUsageFilters[] {
  const calls = vi.mocked(getAdminUsage).mock.calls.map(([filters]) => filters);
  return calls.filter((filters) => !calls.some((other) => other.since === filters.until));
}

/** Resolve a selection and its comparison with different numbers. */
function answer(current: AdminUsage, previous: AdminUsage | Error) {
  vi.mocked(getAdminUsage).mockImplementation(async (filters) => {
    const calls = vi.mocked(getAdminUsage).mock.calls.map(([f]) => f);
    const comparison = calls.some((other) => other.since === filters.until);
    if (!comparison) return current;
    if (previous instanceof Error) throw previous;
    return previous;
  });
}

/** Wait for a selection's numbers: the chart is drawn only once they arrived. */
async function loaded() {
  await screen.findByRole('group', { name: 'Chart' });
}

/** The value a headline shows for one label. */
function headline(label: string): HTMLElement {
  const term = screen.getAllByRole('term').find((element) => element.textContent === label);
  if (!term?.nextElementSibling) throw new Error(`no headline ${label}`);
  return term.nextElementSibling as HTMLElement;
}

function params(href: string | null): Record<string, string> {
  return Object.fromEntries(new URLSearchParams(href!.slice(href!.indexOf('?') + 1)));
}

beforeEach(() => {
  vi.clearAllMocks();
  search.value = '';
  auth.access = { allowed: true, permissions: ['agent.use', 'agent.admin'] };
  auth.id = 'admin-1';
  vi.mocked(getAdminUsage).mockResolvedValue(usage());
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('admin usage page', () => {
  it.each<AgentAccessApi | undefined>([
    undefined,
    { allowed: false, permissions: ['agent.admin'] },
    { allowed: true, permissions: ['agent.use'] },
  ])('does not read aggregated usage without a current admin permission: %j', (access) => {
    auth.access = access;
    render(<AdminUsagePageComponent />);
    expect(screen.getByText('Admin access required')).toBeInTheDocument();
    expect(getAdminUsage).not.toHaveBeenCalled();
  });

  it('defaults to an absolute seven-day window, compared with the week before, and shows its numbers and links', async () => {
    render(<AdminUsagePageComponent />);
    await loaded();
    const [selection] = reads();
    expect(Date.parse(selection.until!) - Date.parse(selection.since!)).toBe(7 * DAY_MS);
    expect(selection.user_id).toBeUndefined();
    await waitFor(() => expect(getAdminUsage).toHaveBeenCalledTimes(2));
    const comparison = vi.mocked(getAdminUsage).mock.calls[1][0];
    expect(comparison.until).toBe(selection.since);
    expect(Date.parse(comparison.until!) - Date.parse(comparison.since!)).toBe(7 * DAY_MS);
    expect(screen.getByLabelText('Turn created')).toHaveTextContent('Last 7 days');
    expect(
      within(screen.getByRole('navigation', { name: 'Admin sections' })).getByRole('link', {
        name: 'Usage',
      }),
    ).toHaveAttribute('aria-current', 'page');

    // Each day of the chart links to that day in Activity.
    const day = screen.getByRole('link', { name: 'Sep 3 · 40.1K · 4 turns' });
    expect(params(day.getAttribute('href'))).toEqual({
      since: '2026-09-03T00:00:00Z',
      until: '2026-09-04T00:00:00Z',
    });
    expect(day.getAttribute('href')!.startsWith('/admin/activity?')).toBe(true);
    // A day the window cuts is named as part of one, and an empty day as such.
    expect(
      screen.getByRole('link', { name: 'Sep 4 (part of the day) · no turns' }),
    ).toBeInTheDocument();

    // A user, and the whole selection, link to Activity.
    expect(
      params(screen.getByRole('link', { name: 'Open owner-one in Activity' }).getAttribute('href')),
    ).toEqual({ since: selection.since, until: selection.until, user_id: 'owner-one' });
    const whole = screen.getByRole('link', { name: /^Open in Activity/ });
    expect(whole.getAttribute('href')!.startsWith('/admin/activity?')).toBe(true);
    expect(params(whole.getAttribute('href'))).toEqual({
      since: selection.since,
      until: selection.until,
    });
  });

  it('shows the numbers without a change when the previous window cannot be read', async () => {
    answer(usage(), new APIError('SERVER_ERROR', 'boom', 500));
    render(<AdminUsagePageComponent />);
    await loaded();
    await waitFor(() => expect(getAdminUsage).toHaveBeenCalledTimes(2));
    expect(headline('Input tokens')).toHaveTextContent('40.1K');
    expect(screen.queryByText(/%$/, { selector: 'span[title]' })).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('says so when no turn was created in the window', async () => {
    vi.mocked(getAdminUsage).mockResolvedValue(
      usage({
        summary: aggregate({
          run_count: 0,
          attempt_count: 0,
          runs_with_snapshot: 0,
          status_counts: { available: 0, partial: 0, pending: 0, unavailable: 0 },
          totals: null,
          unknown_rows: null,
        }),
        by_user: { group_count: 0, groups: [], other: null },
        by_model: { group_count: 0, groups: [], other: null },
        days: [],
      }),
    );
    render(<AdminUsagePageComponent />);
    await screen.findByText('No turns were created in this window.');
    expect(screen.queryByRole('term')).not.toBeInTheDocument();
  });

  it('switches the chart between metrics', async () => {
    render(<AdminUsagePageComponent />);
    await loaded();
    const chart = screen.getByRole('group', { name: 'Chart' });
    fireEvent.click(within(chart).getByRole('button', { name: 'Output tokens' }));
    expect(within(chart).getByRole('button', { name: 'Output tokens' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByRole('link', { name: 'Sep 3 · 413 · 4 turns' })).toBeInTheDocument();
  });

  it('narrows the whole page to a user and keeps the window', async () => {
    render(<AdminUsagePageComponent />);
    await loaded();
    const [first] = reads();
    fireEvent.click(screen.getByRole('button', { name: 'Show only owner-one' }));
    await waitFor(() => expect(reads()).toHaveLength(2));
    expect(reads()[1]).toEqual({ since: first.since, until: first.until, user_id: 'owner-one' });
    // The comparison is narrowed the same way.
    await waitFor(() => expect(getAdminUsage).toHaveBeenCalledTimes(4));
    expect(vi.mocked(getAdminUsage).mock.calls[3][0].user_id).toBe('owner-one');

    fireEvent.click(await screen.findByRole('button', { name: 'Remove the user filter' }));
    await waitFor(() => expect(reads()).toHaveLength(3));
    expect(reads()[2]).toEqual({ since: first.since, until: first.until });
  });

  it('re-anchors the window when another one is chosen, keeping the identities', async () => {
    search.value = 'since=2026-08-01T00:00:00.000Z&until=2026-08-08T00:00:00.000Z&model=model-a';
    render(<AdminUsagePageComponent />);
    await loaded();
    chooseOption(screen.getByLabelText('Turn created'), 'Last 30 days');
    await waitFor(() => expect(reads()).toHaveLength(2));
    const second = reads()[1];
    expect(Date.parse(second.until!) - Date.parse(second.since!)).toBe(30 * DAY_MS);
    expect(Date.now() - Date.parse(second.until!)).toBeLessThan(60_000);
    expect(second.model).toBe('model-a');
    expect(screen.getByLabelText('Turn created')).toHaveTextContent('Last 30 days');
  });

  it('re-anchors a window chosen here on Refresh', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-09-28T09:00:00.000Z'));
    render(<AdminUsagePageComponent />);
    await loaded();
    vi.setSystemTime(new Date('2026-09-28T10:00:00.000Z'));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(reads()).toHaveLength(2));
    expect(reads()[1]).toEqual({
      since: '2026-09-21T10:00:00.000Z',
      until: '2026-09-28T10:00:00.000Z',
    });
  });

  it('keeps a linked window exactly on Refresh, and its numbers when that read fails', async () => {
    // A linked window is re-read exactly, so its numbers stay on screen. A
    // window chosen here moves to now, which is another selection.
    search.value = 'since=2026-08-01T00:00:00.000Z&until=2026-08-08T00:00:00.000Z';
    render(<AdminUsagePageComponent />);
    await loaded();
    await waitFor(() => expect(getAdminUsage).toHaveBeenCalledTimes(2));
    vi.mocked(getAdminUsage).mockRejectedValueOnce(new APIError('SERVER_ERROR', 'boom', 500));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(reads()).toHaveLength(2));
    expect(reads()[1]).toEqual(reads()[0]);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('The numbers below are from the previous read.');
    expect(headline('Input tokens')).toHaveTextContent('40.1K');
  });

  it('clears the numbers and shows the permission state when access is revoked', async () => {
    render(<AdminUsagePageComponent />);
    await loaded();
    await waitFor(() => expect(getAdminUsage).toHaveBeenCalledTimes(2));
    vi.mocked(getAdminUsage).mockRejectedValue(new APIError('INVALID_TOKEN', 'no', 403));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await screen.findByText('Admin access required');
    expect(screen.queryByText('40.1K')).not.toBeInTheDocument();
  });

  it('discards a response for a selection that is no longer applied', async () => {
    const pending: { filters: AdminUsageFilters; resolve: (value: AdminUsage) => void }[] = [];
    vi.mocked(getAdminUsage).mockImplementation(
      (filters) => new Promise<AdminUsage>((resolve) => pending.push({ filters, resolve })),
    );
    render(<AdminUsagePageComponent />);
    chooseOption(screen.getByLabelText('Turn created'), 'Last 30 days');
    await waitFor(() => expect(pending).toHaveLength(4));
    // The first selection's answer arrives last and must not be shown.
    pending[2].resolve(usage({ summary: aggregate({ run_count: 9 }) }));
    pending[0].resolve(usage({ summary: aggregate({ run_count: 5 }) }));
    await waitFor(() => expect(headline('Turns')).toHaveTextContent('9'));
    await act(async () => {});
    expect(headline('Turns')).toHaveTextContent('9');
  });

  it('never shows one selection’s numbers while another loads', async () => {
    render(<AdminUsagePageComponent />);
    await loaded();
    const pending: ((value: AdminUsage) => void)[] = [];
    vi.mocked(getAdminUsage).mockImplementation(
      () => new Promise<AdminUsage>((resolve) => pending.push(resolve)),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Show only owner-one' }));
    // Links built from the old numbers would point at turns they do not describe.
    await screen.findByText('Loading usage…');
    expect(screen.queryByRole('link', { name: 'Open owner-one in Activity' })).toBeNull();
    expect(screen.queryByRole('term')).not.toBeInTheDocument();
    await waitFor(() => expect(pending).toHaveLength(2));
    pending[0](usage({ summary: aggregate({ run_count: 3 }) }));
    await waitFor(() => expect(headline('Turns')).toHaveTextContent('3'));
  });

  it('writes its selection into the address bar without reading it twice', async () => {
    const replace = vi.spyOn(window.history, 'replaceState');
    render(<AdminUsagePageComponent />);
    await loaded();
    await waitFor(() => expect(replace).toHaveBeenCalled());
    const written = String(replace.mock.calls.at(-1)?.[2]);
    const [selection] = reads();
    expect(params(written)).toEqual({ since: selection.since, until: selection.until });
    // The router hands the write back as a new query. It is the selection
    // already on screen, so it is not read again.
    await act(async () => search.set(written.slice(written.indexOf('?') + 1)));
    expect(getAdminUsage).toHaveBeenCalledTimes(2);
    // Another address, such as the Usage tab itself, is a new selection.
    await act(async () => search.set(''));
    await waitFor(() => expect(reads()).toHaveLength(2));
    replace.mockRestore();
  });

  it('follows a URL that changes while the page stays mounted', async () => {
    render(<AdminUsagePageComponent />);
    await loaded();
    search.set('since=2026-08-01T00:00:00.000Z&until=2026-08-08T00:00:00.000Z&user_id=owner-two');
    await waitFor(() => expect(reads()).toHaveLength(2));
    expect(reads()[1]).toEqual({
      since: '2026-08-01T00:00:00.000Z',
      until: '2026-08-08T00:00:00.000Z',
      user_id: 'owner-two',
    });
    expect(await screen.findByTitle('owner-two')).toBeInTheDocument();
    expect(screen.getByLabelText('Turn created')).toHaveTextContent('Custom');
    expect(screen.getByText('Aug 1 – Aug 8')).toBeInTheDocument();
  });

  it('reports a link this page cannot serve instead of widening it', async () => {
    search.value = 'since=2026-09-01T00:00:00.000Z&until=2026-09-08T00:00:00.000Z&host=x';
    const replace = vi.spyOn(window.history, 'replaceState');
    render(<AdminUsagePageComponent />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Unsupported filter: host');
    expect(getAdminUsage).not.toHaveBeenCalled();
    // Writing the default selection back would replace the link being
    // reported, and the remount that follows would read every owner instead.
    await act(async () => {});
    expect(replace).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Refresh' })).toBeDisabled();
    replace.mockRestore();
  });

  it('lets choosing a window replace a link this page cannot serve', async () => {
    search.value = 'since=2026-09-01T00:00:00.000Z&until=2026-09-08T00:00:00.000Z&host=x';
    const replace = vi.spyOn(window.history, 'replaceState');
    render(<AdminUsagePageComponent />);
    await screen.findByRole('alert');
    chooseOption(screen.getByLabelText('Turn created'), 'Last 30 days');
    await waitFor(() => expect(reads()).toHaveLength(1));
    const [selection] = reads();
    expect(Date.parse(selection.until!) - Date.parse(selection.since!)).toBe(30 * DAY_MS);
    await waitFor(() => expect(replace).toHaveBeenCalled());
    expect(String(replace.mock.calls.at(-1)?.[2])).not.toContain('host=x');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    replace.mockRestore();
  });

  it('marks an account that can no longer run agents, in People’s words, and links to it', async () => {
    vi.mocked(lookupAccounts).mockResolvedValue({
      accounts: [{ id: 'owner-one', email: 'one@example.edu' } as AccountEntry],
    });
    vi.mocked(getAdminUsage).mockResolvedValue(
      usage({ accounts: { 'owner-one': { status: 'suspended', admission: 'revoked' } } }),
    );
    render(<AdminUsagePageComponent />);
    await loaded();
    const users = screen.getByRole('region', { name: 'Users' });
    // The name links to the account; the row has no second link to it.
    expect(await within(users).findByRole('link', { name: 'one@example.edu' })).toHaveAttribute(
      'href',
      '/admin/users/owner-one',
    );
    const suspended = within(users).getByText('Suspended');
    expect(suspended.closest('li')).toHaveAttribute(
      'title',
      expect.stringMatching(/^one@example\.edu\nowner-one\nSuspended\n3 turns/),
    );
    expect(within(users).queryByRole('link', { name: /^Open the account of/ })).toBeNull();
    // An owner with no account here has neither a status nor a link to one.
    const [, second] = within(users).getAllByRole('listitem');
    expect(second).not.toHaveTextContent('Suspended');
    expect(second.querySelector('a[href^="/admin/users/"]')).toBeNull();
  });

  it('names a ranked account as Admin → Users does, and keeps its id in the tooltip and the CSV', async () => {
    vi.mocked(lookupAccounts).mockResolvedValue({
      accounts: [{ id: 'owner-one', email: 'one@example.edu' } as AccountEntry],
    });
    render(<AdminUsagePageComponent />);
    await loaded();
    const users = screen.getByRole('region', { name: 'Users' });
    const named = await within(users).findByRole('button', { name: 'Show only one@example.edu' });
    expect(named.closest('li')).toHaveAttribute(
      'title',
      expect.stringMatching(/^one@example\.edu\nowner-one\n3 turns · 30,413 tokens reported/),
    );
    // An id with no account here stays the name.
    expect(within(users).getByRole('button', { name: 'Show only owner-two' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Download users as CSV' }));
    const text = await vi.mocked(saveFile).mock.calls[0][0].text();
    expect(text.split('\r\n')[1]).toBe('owner-one,,3,30413,30000,413,75');
  });

  it('names a user as every admin page names an account, and the rest of its row narrows', async () => {
    vi.mocked(getAdminUsage).mockResolvedValue(
      usage({ accounts: { 'owner-one': { status: 'suspended', admission: 'approved' } } }),
    );
    vi.mocked(lookupAccounts).mockResolvedValueOnce({
      accounts: [
        {
          id: 'owner-one',
          email: 'one@example.edu',
          status: 'suspended',
          identity: { user_name: 'Owner One', email: 'one@example.edu' },
        } as AccountEntry,
      ],
    });
    render(<AdminUsagePageComponent />);
    await loaded();
    const users = screen.getByRole('region', { name: 'Users' });
    const name = await within(users).findByRole('link', { name: 'Owner One one@example.edu' });
    expect(name).toHaveAttribute('href', '/admin/users/owner-one');
    // The status shows once, as the ranking's pill.
    expect(within(users).getAllByText('Suspended')).toHaveLength(1);
    fireEvent.click(within(users).getByRole('button', { name: 'Show only one@example.edu' }));
    await waitFor(() => expect(reads()).toHaveLength(2));
    expect(reads()[1].user_id).toBe('owner-one');
  });

  it('reads a change from a near-zero baseline as the value before', async () => {
    answer(usage(), usage({ summary: reporting(700) }));
    render(<AdminUsagePageComponent />);
    await loaded();
    await waitFor(() =>
      expect(headline('Input tokens').nextElementSibling).toHaveTextContent('from 700'),
    );
    const reading = within(headline('Input tokens').nextElementSibling as HTMLElement).getByText(
      'from 700',
    );
    expect(reading).toHaveAttribute('title', 'Previous 7 days: 700 (57×)');
    expect(reading).toHaveTextContent('from 700 in the previous 7 days');
    // The same number of turns is still a percentage.
    expect(headline('Turns').nextElementSibling).toHaveTextContent('0%');
  });

  it('names the window a change is from beside it, where everyone reads it', async () => {
    answer(usage({ summary: reporting(160_000) }), usage({ summary: reporting(40_000) }));
    render(<AdminUsagePageComponent />);
    await loaded();
    const change = () => headline('Input tokens').nextElementSibling as HTMLElement;
    await waitFor(() => expect(change()).toHaveTextContent('+300% from the previous 7 days'));
    expect(within(change()).getByText('previous 7 days').closest('.sr-only')).toBeNull();
  });

  /** A day of the chart's fixture, covering `hours` of it, with this many input tokens. */
  const chartDay = (date: string, input: number, hours = 24) => ({
    date,
    since: `${date}T00:00:00Z`,
    until: new Date(Date.parse(`${date}T00:00:00Z`) + hours * 3_600_000).toISOString(),
    usage: reporting(input, { run_count: 1 }),
  });
  /** A day's bar in the chart, found by the start of its name. */
  const bar = (name: RegExp) =>
    within(screen.getByRole('region', { name: 'Input tokens by day' })).getByRole('link', { name })
      .firstElementChild as HTMLElement;

  it('draws each day in a legible ink, and the day read out above the chart in its own', async () => {
    answer(
      usage({ days: [chartDay('2026-09-03', 40_000), chartDay('2026-09-04', 20_000, 9)] }),
      usage(),
    );
    render(<AdminUsagePageComponent />);
    await loaded();
    const chart = screen.getByRole('region', { name: 'Input tokens by day' });
    const shown = () =>
      within(chart)
        .getAllByRole('link')
        .filter((link) => link.firstElementChild?.hasAttribute('data-shown'))
        .map((link) => link.getAttribute('aria-label'));
    // The latest day is read out until another is pointed at. It is only part
    // of a day so far, so it is outlined in its ink.
    expect(bar(/^Sep 4 \(part of the day\)/)).toHaveClass('outline-2', 'outline-foreground');
    expect(shown()).toEqual([expect.stringMatching(/^Sep 4/)]);
    expect(bar(/^Sep 3/)).toHaveClass('bg-muted');
    fireEvent.mouseEnter(within(chart).getByRole('link', { name: /^Sep 3/ }));
    expect(shown()).toEqual([expect.stringMatching(/^Sep 3/)]);
    expect(bar(/^Sep 3/)).toHaveClass('bg-foreground');
    expect(bar(/^Sep 4/)).toHaveClass('outline-2', 'outline-muted');
  });

  it('draws no bar for a part of a day without tokens, and a bar for one with a few', async () => {
    answer(
      usage({
        days: [
          // The window starts late on Sep 2 and ends early on Sep 4.
          { ...chartDay('2026-09-02', 500, 24), since: '2026-09-02T20:00:00Z' },
          chartDay('2026-09-03', 1_000_000),
          chartDay('2026-09-04', 0, 9),
        ],
      }),
      usage(),
    );
    render(<AdminUsagePageComponent />);
    await loaded();
    const empty = bar(/^Sep 4 \(part of the day\)/);
    expect(empty.style.height).toBe('0%');
    expect(empty.className).not.toMatch(/(?:^|\s)(?:bg|outline|border)-(?:muted|foreground)/);
    // A few tokens still draw the smallest bar, its outline inside its edge.
    const few = bar(/^Sep 2 \(part of the day\)/);
    expect(few.style.height).toBe('2%');
    expect(few).toHaveClass('outline-2', '-outline-offset-2', 'outline-muted');
    expect(few.className).not.toMatch(/(?:^|\s)border/);
  });

  it('estimates what provided models cost, and says it is an estimate of those alone', async () => {
    const cost = (microusd: number, before: number): AdminUsageProvidedCost => ({
      first_day: '2026-09-03',
      last_day: '2026-09-10',
      cost_microusd: microusd,
      requests: 12,
      estimated_requests: 0,
      by_user: { 'owner-one': 1_000_000 },
      by_model: { 'model-a': microusd },
      previous: {
        first_day: '2026-08-26',
        last_day: '2026-09-02',
        cost_microusd: before,
        requests: 10,
      },
    });
    // The previous window's own record ends on Sep 3, a day this one counts
    // too: the change is from the eight UTC days before Sep 3 instead.
    answer(
      usage({ provided_cost: cost(1_250_000, 1_000_000) }),
      usage({ provided_cost: cost(1_200_000, 0) }),
    );
    render(<AdminUsagePageComponent />);
    await loaded();
    const reading = within(headline('Estimated cost').nextElementSibling as HTMLElement).getByText(
      '+25%',
    );
    expect(reading).toHaveAttribute('title', 'Previous 8 UTC days, Aug 26 – Sep 2: $1.00');
    expect(reading).toHaveTextContent('+25% from the previous 8 UTC days, Aug 26 – Sep 2');
    expect(headline('Estimated cost')).toHaveTextContent('$1.25');
    expect(headline('Estimated cost').nextElementSibling).toHaveTextContent('provided models');
    expect(headline('Estimated cost').nextElementSibling).toHaveTextContent('whole UTC days');
    expect(screen.getByText('Estimated cost')).toHaveAttribute(
      'title',
      expect.stringMatching(
        /^Provided models only: .* The relay records cost by whole UTC day, so this covers Sep 3 – Sep 10, which can start before the window and end after it\. An estimate, not a bill\./,
      ),
    );
    const users = screen.getByRole('region', { name: 'Users' });
    expect(within(users).getByText('Est. cost')).toBeInTheDocument();
    const [first, second] = within(users).getAllByRole('listitem');
    expect(first).toHaveTextContent('$1.0000');
    // Nothing the relay recorded for this owner: no cost to show.
    expect(second).toHaveTextContent('—');
  });

  it('shows no cost where the deployment recorded no provided-model request', async () => {
    vi.mocked(getAdminUsage).mockResolvedValue(
      usage({
        provided_cost: {
          first_day: '2026-09-03',
          last_day: '2026-09-10',
          cost_microusd: 0,
          requests: 0,
          estimated_requests: 0,
          by_user: {},
          by_model: {},
          previous: {
            first_day: '2026-08-26',
            last_day: '2026-09-02',
            cost_microusd: 0,
            requests: 0,
          },
        },
      }),
    );
    render(<AdminUsagePageComponent />);
    await loaded();
    expect(screen.queryByText('Estimated cost')).not.toBeInTheDocument();
    expect(screen.queryByText('Est. cost')).not.toBeInTheDocument();
  });

  it('downloads each ranking as CSV, and says when the file holds only the rows shown', async () => {
    render(<AdminUsagePageComponent />);
    await loaded();
    const [selection] = reads();
    // Every user is ranked: the file is the whole list.
    fireEvent.click(screen.getByRole('button', { name: 'Download users as CSV' }));
    const [blob, name] = vi.mocked(saveFile).mock.calls[0];
    expect(name).toBe(
      `usage-users-${selection.since!.slice(0, 10)}-to-${selection.until!.slice(0, 10)}.csv`,
    );
    expect((await blob.text()).split('\r\n').slice(0, 2)).toEqual([
      'User,Account status,Turns,Tokens,Input tokens,Output tokens,Share of selection (%)',
      'owner-one,,3,30413,30000,413,75',
    ]);
    // Twenty-two models were combined after the first two: the file has the rows shown.
    const models = screen.getByRole('button', { name: 'Download shown models as CSV' });
    expect(models).toHaveAttribute(
      'title',
      expect.stringContaining('Other adding up the other 20'),
    );
    fireEvent.click(models);
    const text = await vi.mocked(saveFile).mock.calls[1][0].text();
    expect(text.trim().split('\r\n').at(-1)).toMatch(/^Other · 20 models,1,8499,8086,413,/);
  });
});
