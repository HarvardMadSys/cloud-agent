// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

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

import type { AccountEntry } from '@/lib/api/accounts';
import type {
  AdminUsage,
  AdminUsageAggregate,
  AdminUsageBreakdown,
  AdminUsageFilters,
  AdminUsageProvidedCost,
} from '@/lib/api/adminUsage';
import { APIError } from '@/lib/utils/errors';

vi.mock('next/navigation', async () =>
  (await import('../searchParamsTestFixtures')).navigationMock(),
);
vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-1',
}));
vi.mock('@/lib/api/adminUsage', () => ({ getAdminUsage: vi.fn() }));
vi.mock('@/lib/saveFile', () => ({ saveFile: vi.fn() }));

import { lookupAccounts } from '@/lib/api/accountLookup';
import { getAdminUsage } from '@/lib/api/adminUsage';
import { saveFile } from '@/lib/saveFile';
import AdminUsagePageComponent from './page';
import { chooseOption } from '@/components/ui/__tests__/select';
import { deferred } from '@/test/deferred';
import { search } from '../searchParamsTestFixtures';

const DAY_MS = 86_400_000;

function aggregate(overrides: Partial<AdminUsageAggregate> = {}): AdminUsageAggregate {
  return {
    run_count: 4,
    totals: {
      tokens_in: 40_086,
      tokens_out: 413,
      cache_read: 19_712,
      cache_write: null,
      reasoning: null,
    },
    unknown_rows: {
      tokens_in: 0,
      tokens_out: 0,
      cache_read: 0,
      cache_write: 2,
      reasoning: 4,
    },
    status_counts: { available: 4, partial: 0, pending: 0, unavailable: 0 },
    active_runs: 0,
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
    // How many groups exist before the first twenty are taken.
    group_count: groupCount ?? groups.length,
    groups: groups.map((group) => ({ key: group.key, usage: group.usage ?? aggregate() })),
    other: other ? { key: null, usage: other } : null,
  };
}

function usage(overrides: Partial<AdminUsage> = {}): AdminUsage {
  return {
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
        usage: aggregate({ run_count: 0, totals: null }),
      },
    ],
    by_user: breakdown([
      { key: 'owner-one', usage: reporting(30_000, { run_count: 3 }) },
      { key: 'owner-two', usage: reporting(10_086, { run_count: 1 }) },
    ]),
    by_model: breakdown(
      [
        { key: 'model-a', usage: reporting(32_000, { run_count: 2 }) },
        { key: null, usage: aggregate({ run_count: 1, totals: null }) },
      ],
      reporting(8_086, { run_count: 1 }),
      22,
    ),
    accounts: {},
    provided_cost: null,
    ...overrides,
  };
}

/** Without the comparison reads: a comparison ends where the selection it belongs to starts. */
function reads(): AdminUsageFilters[] {
  const calls = vi.mocked(getAdminUsage).mock.calls.map(([filters]) => filters);
  return calls.filter((filters) => !calls.some((other) => other.since === filters.until));
}

function answer(current: AdminUsage, previous: AdminUsage | Error) {
  vi.mocked(getAdminUsage).mockImplementation(async (filters) => {
    const calls = vi.mocked(getAdminUsage).mock.calls.map(([f]) => f);
    const comparison = calls.some((other) => other.since === filters.until);
    if (!comparison) return current;
    if (previous instanceof Error) throw previous;
    return previous;
  });
}

async function loaded() {
  await screen.findByRole('group', { name: 'Chart' });
}

function headline(label: string): HTMLElement {
  const term = screen.getAllByRole('term').find((element) => element.textContent === label);
  const value = term?.nextElementSibling;
  if (!value) throw new Error(`no headline ${label}`);
  return value as HTMLElement;
}

function ranked(ranking: HTMLElement): HTMLElement[] {
  return within(ranking).getAllByRole('row').slice(1);
}

function params(href: string | null): Record<string, string> {
  return Object.fromEntries(new URLSearchParams(href!.slice(href!.indexOf('?') + 1)));
}

beforeEach(() => {
  vi.clearAllMocks();
  search.value = '';
  vi.mocked(getAdminUsage).mockResolvedValue(usage());
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('admin usage page', () => {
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

    const day = screen.getByRole('link', { name: 'Sep 3 · 4 turns' });
    expect(params(day.getAttribute('href'))).toEqual({
      since: '2026-09-03T00:00:00Z',
      until: '2026-09-04T00:00:00Z',
    });
    expect(day.getAttribute('href')!.startsWith('/admin/activity?')).toBe(true);
    expect(
      screen.getByRole('link', { name: 'Sep 4 (part of the day) · no turns' }),
    ).toBeInTheDocument();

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
    await waitFor(() => expect(reads()).toHaveLength(3));
    expect(reads()[1]).toEqual({ since: first.since, until: first.until, user_id: 'owner-one' });
    // All turns of the same window, which the user's are a part of.
    expect(reads()[2]).toEqual({ since: first.since, until: first.until });
    await waitFor(() => expect(getAdminUsage).toHaveBeenCalledTimes(5));
    expect(vi.mocked(getAdminUsage).mock.calls[3][0].user_id).toBe('owner-one');

    fireEvent.click(await screen.findByRole('button', { name: 'Remove the filter User' }));
    await waitFor(() => expect(reads()).toHaveLength(4));
    expect(reads()[3]).toEqual({ since: first.since, until: first.until });
  });

  describe('held to one user', () => {
    const window = 'since=2026-09-01T00:00:00.000Z&until=2026-09-08T00:00:00.000Z';
    const halfOf = (count: number) => Math.floor(count / 2);
    const part = usage({
      summary: reporting(30_000, { run_count: 3 }),
      days: usage().days.map((day) => ({
        ...day,
        usage: { ...day.usage, run_count: halfOf(day.usage.run_count) },
      })),
      by_user: breakdown([{ key: 'owner-one', usage: reporting(30_000, { run_count: 3 }) }]),
      by_model: breakdown([{ key: 'model-a', usage: reporting(30_000, { run_count: 3 }) }]),
    });
    const users = () => screen.getByRole('region', { name: 'Users' });
    const showOne = () => within(users()).findByRole('button', { name: 'Show only owner-one' });

    beforeEach(() => {
      search.value = `${window}&user_id=owner-one`;
    });

    it('draws their part of each day, and marks them among all users', async () => {
      vi.mocked(getAdminUsage).mockImplementation(async ({ user_id }) =>
        user_id ? part : usage(),
      );
      render(<AdminUsagePageComponent />);
      await loaded();
      expect(headline('Turns')).toHaveTextContent('3');
      const busy = usage().days.findIndex((day) => day.usage.run_count > 1);
      const { run_count: all } = usage().days[busy].usage;
      const chart = screen.getByRole('region', { name: 'Turns per day' });
      const bar = within(chart).getAllByRole('link')[busy];
      expect(bar).toHaveAccessibleName(new RegExp(` ${halfOf(all)} of ${all} turns$`));
      expect(bar.querySelector('[data-part]')).toHaveStyle({
        height: `${(halfOf(all) / all) * 100}%`,
      });
      expect(params(bar.getAttribute('href')).user_id).toBe('owner-one');

      expect(ranked(users())).toHaveLength(2);
      expect(await showOne()).toHaveAttribute('aria-pressed', 'true');
      expect(ranked(screen.getByRole('region', { name: 'Models' }))).toHaveLength(1);
      expect(within(users()).getByRole('columnheader', { name: 'Share' })).toHaveAttribute(
        'title',
        'Share of all turns in this window',
      );

      const chosen = await showOne();
      chosen.focus();
      fireEvent.click(chosen);
      await waitFor(async () => expect(await showOne()).toHaveAttribute('aria-pressed', 'false'));
      expect(await showOne()).toHaveFocus();
    });

    it('keeps all turns, the measure and the pressed row while another’s part is read', async () => {
      search.value = window;
      render(<AdminUsagePageComponent />);
      await loaded();
      fireEvent.click(screen.getByRole('button', { name: 'Input tokens' }));
      const answers: ((value: AdminUsage) => void)[] = [];
      vi.mocked(getAdminUsage).mockImplementation(({ user_id }) =>
        user_id ? new Promise((resolve) => answers.push(resolve)) : Promise.resolve(usage()),
      );
      const row = await showOne();
      row.focus();
      fireEvent.click(row);
      expect(row).toHaveAttribute('aria-pressed', 'true');
      expect(row).toHaveFocus();
      expect(ranked(users())).toHaveLength(2);
      expect(screen.getByRole('region', { name: 'Input tokens per day' })).toBeInTheDocument();
      expect(document.querySelector('[data-part]')).toBeNull();
      await act(async () => answers.forEach((resolve) => resolve(part)));
      expect(document.querySelector('[data-part]')).not.toBeNull();
      expect(screen.getByRole('region', { name: 'Input tokens per day' })).toBeInTheDocument();

      fireEvent.click(screen.getByRole('button', { name: 'Remove the filter User' }));
      await waitFor(async () => expect(await showOne()).toHaveAttribute('aria-pressed', 'false'));
    });

    it('lets go of the user while nothing is read yet', async () => {
      vi.mocked(getAdminUsage).mockImplementation(() => new Promise(() => {}));
      render(<AdminUsagePageComponent />);
      await screen.findByText('Loading usage…');
      const remove = screen.getByRole('button', { name: 'Remove the filter User' });
      expect(remove.closest('[data-outline]')).toBeNull();
      fireEvent.click(remove);
      await waitFor(() => expect(remove).not.toBeInTheDocument());
    });

    it('starts from the newest all-turns figures that it showed', async () => {
      search.value = window;
      const { unmount } = render(<AdminUsagePageComponent />);
      await loaded();
      unmount();
      const newer = usage({
        by_user: breakdown([{ key: 'owner-one' }, { key: 'owner-two' }, { key: 'owner-three' }]),
      });
      vi.mocked(getAdminUsage).mockResolvedValue(newer);
      render(<AdminUsagePageComponent />);
      await waitFor(() => expect(ranked(users())).toHaveLength(3));
      vi.mocked(getAdminUsage).mockImplementation(() => new Promise(() => {}));
      fireEvent.click(await showOne());
      await waitFor(async () => expect(await showOne()).toHaveAttribute('aria-pressed', 'true'));
      expect(ranked(users())).toHaveLength(3);
    });

    it('calls nothing old over a page without figures', async () => {
      search.value = window;
      const { unmount } = render(<AdminUsagePageComponent />);
      await loaded();
      unmount();
      search.value = `${window}&user_id=owner-one`;
      vi.mocked(getAdminUsage).mockRejectedValue(new APIError('INTERNAL', 'down', 500));
      render(<AdminUsagePageComponent />);
      expect(await screen.findByText('Could not load usage.')).toBeInTheDocument();
      expect(screen.getAllByRole('button', { name: 'Try again' })).toHaveLength(1);
    });

    it('says so when a Refresh could not renew all turns', async () => {
      vi.mocked(getAdminUsage).mockImplementation(async ({ user_id }) =>
        user_id ? part : usage(),
      );
      render(<AdminUsagePageComponent />);
      await loaded();
      vi.mocked(getAdminUsage).mockImplementation(async ({ user_id }) => {
        if (!user_id) throw new APIError('INTERNAL', 'down', 500);
        return part;
      });
      fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
      expect(await screen.findByRole('button', { name: 'Try again' })).toBeInTheDocument();
      expect(ranked(users())).toHaveLength(2);
    });

    it('draws the part alone where all turns cannot be read, and says so', async () => {
      vi.mocked(getAdminUsage).mockImplementation(async ({ user_id }) => {
        if (!user_id) throw new APIError('INTERNAL', 'down', 500);
        return part;
      });
      render(<AdminUsagePageComponent />);
      await loaded();
      expect(
        screen.getByText('All turns could not be read, so this part is drawn alone.'),
      ).toBeInTheDocument();
      expect(ranked(users())).toHaveLength(1);
      expect(document.querySelector('[data-part]')).toBeNull();
    });
  });

  it('re-anchors the window when another one is chosen, keeping the identities', async () => {
    search.value = 'since=2026-08-01T00:00:00.000Z&until=2026-08-08T00:00:00.000Z&model=model-a';
    render(<AdminUsagePageComponent />);
    await loaded();
    chooseOption(screen.getByLabelText('Turn created'), 'Last 30 days');
    await waitFor(() => expect(reads()).toHaveLength(4));
    const second = reads()[2];
    expect(Date.parse(second.until!) - Date.parse(second.since!)).toBe(30 * DAY_MS);
    expect(Date.now() - Date.parse(second.until!)).toBeLessThan(60_000);
    expect(second.model).toBe('model-a');
    expect(screen.getByLabelText('Turn created')).toHaveTextContent('Last 30 days');
  });

  it('has one heading of its name, and one for each part of the page', async () => {
    render(<AdminUsagePageComponent />);
    await loaded();
    const headings = screen.getAllByRole('heading').map((heading) => heading.textContent);
    expect(headings).toEqual(['Usage', 'Per day', 'Users', 'Models']);
  });

  it('reads the last 24 hours, against the 24 before', async () => {
    answer(usage(), usage({ summary: aggregate({ run_count: 2 }) }));
    render(<AdminUsagePageComponent />);
    await loaded();
    chooseOption(screen.getByLabelText('Turn created'), 'Last 24 hours');
    await waitFor(() => expect(reads()).toHaveLength(2));
    const { since, until } = reads()[1];
    expect(Date.parse(until!) - Date.parse(since!)).toBe(DAY_MS);
    expect(screen.getByLabelText('Turn created')).toHaveTextContent('Last 24 hours');
    await waitFor(() =>
      expect(headline('Turns').nextElementSibling).toHaveTextContent('+100% from the previous day'),
    );
  });

  describe('of days chosen here', () => {
    const typeDay = (label: string, value: string) =>
      fireEvent.input(screen.getByLabelText(label), { target: { value } });
    /** As a click on a day of the calendar: the day, then the calendar closes over it. */
    const pickDay = (label: string, value: string) => {
      typeDay(label, value);
      fireEvent.change(screen.getByLabelText(label));
    };

    async function open() {
      vi.useFakeTimers({ toFake: ['Date'] });
      vi.setSystemTime(new Date('2026-09-28T09:30:00.000Z'));
      render(<AdminUsagePageComponent />);
      await loaded();
      await waitFor(() => expect(getAdminUsage).toHaveBeenCalledTimes(2));
      chooseOption(screen.getByLabelText('Turn created'), 'Dates…');
    }

    it('starts from the days on screen, and reads whole UTC days once one is changed', async () => {
      await open();
      expect(screen.getByLabelText('From')).toHaveValue('2026-09-21');
      expect(screen.getByLabelText('To')).toHaveValue('2026-09-28');
      expect(screen.getByText('09:30 to 09:30 UTC')).toBeInTheDocument();
      expect(getAdminUsage).toHaveBeenCalledTimes(2);

      pickDay('To', '2026-09-24');
      await waitFor(() => expect(reads()).toHaveLength(2));
      expect(reads()[1]).toEqual({
        since: '2026-09-21T00:00:00.000Z',
        until: '2026-09-25T00:00:00.000Z',
      });
      expect(screen.queryByText(/UTC$/)).toBeNull();
      chooseOption(screen.getByLabelText('Turn created'), 'Last 7 days');
      expect(screen.queryByLabelText('From')).toBeNull();
    });

    it.each([
      ['From', '2026-09-29', 'From is after To.'],
      ['To', '2026-09-20', 'From is after To.'],
      ['To', '2026-09-29', 'To is after today, Sep 28 UTC.'],
      ['From', '2026-06-30', 'Choose at most 90 days.'],
      ['From', '0202-09-21', 'Type both days in full.'],
      ['To', '', 'Type both days in full.'],
    ])('keeps the window while %s is %s, and says why', async (field, value, reason) => {
      await open();
      pickDay(field, value);
      expect(screen.getByText(`${reason} Showing Sep 21 – Sep 28.`)).toBeInTheDocument();
      expect(screen.getByLabelText(field)).toHaveValue(value);
      expect(screen.getByLabelText(field)).toHaveAttribute('aria-invalid', 'true');
      expect(getAdminUsage).toHaveBeenCalledTimes(2);
      expect(headline('Input tokens')).toHaveTextContent('40.1K');

      pickDay('From', '2026-09-22');
      pickDay('To', '2026-09-24');
      expect(screen.queryByText(/Showing/)).toBeNull();
      expect(screen.getByLabelText(field)).not.toHaveAttribute('aria-invalid');
      await waitFor(() =>
        expect(reads().at(-1)).toEqual({
          since: '2026-09-22T00:00:00.000Z',
          until: '2026-09-25T00:00:00.000Z',
        }),
      );
    });

    it('waits for the next key, and not once the field is left', async () => {
      await open();
      const to = screen.getByLabelText('To');
      vi.useFakeTimers({ now: Date.now() });
      const type = (value: string) => {
        fireEvent.keyDown(to, { key: value.at(-1) });
        typeDay('To', value);
      };
      // 27 is typed as 02 first, which is before From.
      type('2026-09-02');
      act(() => vi.advanceTimersByTime(300));
      type('2026-09-27');
      act(() => vi.advanceTimersByTime(300));
      expect(screen.queryByText(/Showing/)).toBeNull();
      expect(getAdminUsage).toHaveBeenCalledTimes(2);
      act(() => vi.advanceTimersByTime(300));
      expect(reads()[1].until).toBe('2026-09-28T00:00:00.000Z');

      type('2026-09-02');
      act(() => vi.advanceTimersByTime(600));
      expect(screen.getByText('From is after To. Showing Sep 21 – Sep 27.')).toBeInTheDocument();
      expect(to).toHaveValue('2026-09-02');

      type('2026-09-26');
      fireEvent.blur(to);
      expect(reads()[2].until).toBe('2026-09-27T00:00:00.000Z');
      expect(screen.queryByText(/Showing/)).toBeNull();
    });

    it('waits for the next day too while the calendar is open', async () => {
      await open();
      vi.useFakeTimers({ now: Date.now() });
      for (const day of ['25', '24', '23']) {
        typeDay('To', `2026-09-${day}`);
        act(() => vi.advanceTimersByTime(300));
      }
      expect(getAdminUsage).toHaveBeenCalledTimes(2);
      act(() => vi.advanceTimersByTime(300));
      expect(reads()).toHaveLength(2);
      expect(reads()[1].until).toBe('2026-09-24T00:00:00.000Z');
    });

    it.each([
      ['other days', 'since=2026-08-01T00:00:00.000Z&until=2026-08-08T00:00:00.000Z', '2026-08-07'],
      [
        'a part of the same days',
        'since=2026-08-10T09:00:00.000Z&until=2026-08-12T14:00:00.000Z',
        '2026-08-12',
      ],
    ])('lets go of what was typed when Back leads to %s', async (_what, before, last) => {
      search.value = 'since=2026-08-10T00:00:00.000Z&until=2026-08-13T00:00:00.000Z';
      render(<AdminUsagePageComponent />);
      await loaded();
      vi.useFakeTimers({ now: Date.now() });
      typeDay('To', '2026-08-11');
      act(() => search.set(before));
      expect(screen.getByLabelText('To')).toHaveValue(last);
      act(() => vi.advanceTimersByTime(1000));
      expect(screen.getByLabelText('To')).toHaveValue(last);
      const params = new URLSearchParams(before);
      expect(reads().at(-1)).toEqual(Object.fromEntries(params));
    });

    it('ends today’s part now, and keeps its numbers when a later read fails', async () => {
      await open();
      pickDay('From', '2026-09-26');
      await waitFor(() => expect(reads()).toHaveLength(2));
      expect(reads()[1]).toEqual({
        since: '2026-09-26T00:00:00.000Z',
        until: '2026-09-28T09:30:00.000Z',
      });
      expect(screen.getByText('00:00 to 09:30 UTC')).toBeInTheDocument();
      await loaded();
      await waitFor(() => expect(getAdminUsage).toHaveBeenCalledTimes(4));

      vi.setSystemTime(new Date('2026-09-28T10:00:00.000Z'));
      vi.mocked(getAdminUsage).mockRejectedValue(new APIError('SERVER_ERROR', 'boom', 500));
      fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
      await waitFor(() => expect(reads()).toHaveLength(3));
      expect(reads()[2]).toEqual({
        since: '2026-09-26T00:00:00.000Z',
        until: '2026-09-28T10:00:00.000Z',
      });
      const at = new Date('2026-09-28T09:30:00.000Z');
      const time = `${String(at.getHours()).padStart(2, '0')}:${String(at.getMinutes()).padStart(2, '0')}`;
      const failed = `Could not refresh. Showing ${time}.`;
      expect(await screen.findByText(failed)).toBeInTheDocument();
      expect(headline('Input tokens')).toHaveTextContent('40.1K');

      // The notice stays in its place while it is tried again.
      const again = deferred<AdminUsage>();
      vi.mocked(getAdminUsage).mockReturnValue(again.promise);
      fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
      expect(screen.getByText(failed)).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Try again' })).toHaveAttribute(
        'aria-disabled',
        'true',
      );
      await act(async () => again.resolve(usage()));
      expect(screen.queryByText(failed)).toBeNull();
    });

    it('shows no change from a shorter window before than its own', async () => {
      await open();
      pickDay('From', '2026-09-26');
      await waitFor(() => expect(getAdminUsage).toHaveBeenCalledTimes(4));
      const reading = () => headline('Input tokens').nextElementSibling?.textContent;
      await waitFor(() => expect(reading()).toContain('0% from the previous window'));

      // Half an hour more to today, and nothing new about the window before.
      vi.setSystemTime(new Date('2026-09-28T10:00:00.000Z'));
      vi.mocked(getAdminUsage).mockImplementation(async ({ until }) => {
        if (until!.startsWith('2026-09-26')) throw new APIError('SERVER_ERROR', 'boom', 500);
        return usage({ summary: reporting(80_000) });
      });
      fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
      await waitFor(() => expect(headline('Input tokens')).toHaveTextContent('80K'));
      expect(reading()).toBe('25% cached');
    });
  });

  it('says that nothing matches what it is held to, and lets go of it', async () => {
    search.value =
      'since=2026-08-01T00:00:00.000Z&until=2026-08-08T00:00:00.000Z&model=model-a&repo=a/b';
    vi.mocked(getAdminUsage).mockResolvedValue(
      usage({ summary: aggregate({ run_count: 0, totals: null, unknown_rows: null }) }),
    );
    render(<AdminUsagePageComponent />);
    expect(await screen.findByText('No turns match')).toBeInTheDocument();
    expect(screen.getByTitle('a/b')).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: 'Clear filters' })[1]);
    await waitFor(() => expect(reads()).toHaveLength(2));
    expect(reads()[1]).toEqual({
      since: '2026-08-01T00:00:00.000Z',
      until: '2026-08-08T00:00:00.000Z',
    });
    expect(await screen.findByText('No turns were created in this window.')).toBeInTheDocument();
  });

  it('says why nothing could be read, and reads again', async () => {
    vi.mocked(getAdminUsage).mockRejectedValue(new APIError('SERVER_ERROR', 'boom', 500));
    render(<AdminUsagePageComponent />);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Could not load usage.');
    vi.mocked(getAdminUsage).mockResolvedValue(usage());
    fireEvent.click(within(alert).getByRole('button', { name: 'Try again' }));
    await loaded();
    expect(screen.queryByRole('alert')).toBeNull();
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

  it('never compares new numbers with an older window before them', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-09-28T09:00:00.000Z'));
    const asked = new Map<string, ReturnType<typeof deferred<AdminUsage>>>();
    vi.mocked(getAdminUsage).mockImplementation((filters) => {
      asked.set(filters.until!, deferred<AdminUsage>());
      return asked.get(filters.until!)!.promise;
    });
    const answered = (until: string, input: number) =>
      act(async () => asked.get(until)!.resolve(usage({ summary: reporting(input) })));
    const shown = () => {
      const value = headline('Input tokens');
      return `${value.textContent} ${value.nextElementSibling?.textContent}`;
    };
    render(<AdminUsagePageComponent />);
    await waitFor(() => expect(asked.size).toBe(2));
    await answered('2026-09-28T09:00:00.000Z', 40_000);
    expect(shown()).toMatch(/^40K/);
    await answered('2026-09-21T09:00:00.000Z', 20_000);
    expect(shown()).toMatch(/^40K.*\+100%/);

    vi.setSystemTime(new Date('2026-09-28T10:00:00.000Z'));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(asked.size).toBe(4));
    await answered('2026-09-28T10:00:00.000Z', 80_000);
    expect(shown()).toMatch(/^40K.*\+100%/);
    await act(async () => asked.get('2026-09-21T10:00:00.000Z')!.reject(new Error('Out of reach')));
    expect(shown()).toBe('80K 25% cached');
  });

  it('says what of the figures is not final, and nothing once all of them are', async () => {
    const { status_counts: counts } = aggregate();
    const open = { run_count: 9, active_runs: 3, status_counts: { ...counts, partial: 2 } };
    answer(usage({ summary: aggregate(open) }), usage());
    render(<AdminUsagePageComponent />);
    await loaded();
    const note = screen.getByText(/^Not final: 3 turns queued or running/);
    expect(note).toHaveAttribute('title', expect.stringMatching(/\w/));
    vi.mocked(getAdminUsage).mockResolvedValue(usage());
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(screen.queryByText(/^Not final/)).toBeNull());
    expect(headline('Turns')).toHaveTextContent('4');
  });

  it('keeps a linked window exactly on Refresh, and its numbers when that read fails', async () => {
    // A linked window is re-read exactly; one chosen here moves to now, which is another selection.
    search.value = 'since=2026-08-01T00:00:00.000Z&until=2026-08-08T00:00:00.000Z';
    render(<AdminUsagePageComponent />);
    await loaded();
    await waitFor(() => expect(getAdminUsage).toHaveBeenCalledTimes(2));
    vi.mocked(getAdminUsage).mockRejectedValueOnce(new APIError('SERVER_ERROR', 'boom', 500));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(reads()).toHaveLength(2));
    expect(reads()[1]).toEqual(reads()[0]);
    expect(await screen.findByText(/^Could not refresh\. Showing \d\d:\d\d\.$/)).toBeVisible();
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
    await screen.findByText('Loading usage…');
    expect(screen.queryByRole('term')).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Models' })).toBeNull();
    // All turns are still theirs, and say so.
    expect(ranked(screen.getByRole('region', { name: 'Users' }))).toHaveLength(2);
    await waitFor(() => expect(pending).toHaveLength(3));
    pending[0](usage({ summary: aggregate({ run_count: 3 }) }));
    pending[2](usage());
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
    // The router hands the write back as a new query.
    await act(async () => search.set(written.slice(written.indexOf('?') + 1)));
    expect(getAdminUsage).toHaveBeenCalledTimes(2);
    await act(async () => search.set(''));
    await waitFor(() => expect(reads()).toHaveLength(2));
    replace.mockRestore();
  });

  it('follows a URL that changes while the page stays mounted', async () => {
    render(<AdminUsagePageComponent />);
    await loaded();
    search.set('since=2026-08-01T00:00:00.000Z&until=2026-08-08T00:00:00.000Z&user_id=owner-two');
    await waitFor(() => expect(reads()).toHaveLength(3));
    expect(reads()[1]).toEqual({
      since: '2026-08-01T00:00:00.000Z',
      until: '2026-08-08T00:00:00.000Z',
      user_id: 'owner-two',
    });
    expect(await screen.findByTitle('owner-two')).toBeInTheDocument();
    expect(screen.getByLabelText('Turn created')).toHaveTextContent('Dates…');
    // The window ends as Aug 8 starts.
    expect(screen.getByLabelText('From')).toHaveValue('2026-08-01');
    expect(screen.getByLabelText('To')).toHaveValue('2026-08-07');
  });

  it('reports a link this page cannot serve instead of widening it', async () => {
    search.value = 'since=2026-09-01T00:00:00.000Z&until=2026-09-08T00:00:00.000Z&host=x';
    const replace = vi.spyOn(window.history, 'replaceState');
    render(<AdminUsagePageComponent />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Unsupported filter: host');
    expect(getAdminUsage).not.toHaveBeenCalled();
    // Writing the default selection back would replace the link being reported.
    await act(async () => {});
    expect(replace).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Refresh' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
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
    expect(await within(users).findByRole('link', { name: 'one@example.edu' })).toHaveAttribute(
      'href',
      '/admin/users/owner-one',
    );
    const suspended = within(users).getByText('Suspended');
    expect(suspended.closest('tr')).toHaveAttribute(
      'title',
      expect.stringMatching(/^one@example\.edu\nowner-one\nSuspended\n3 turns/),
    );
    expect(within(users).queryByRole('link', { name: /^Open the account of/ })).toBeNull();
    const [, second] = ranked(users);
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
    expect(named.closest('tr')).toHaveAttribute(
      'title',
      expect.stringMatching(/^one@example\.edu\nowner-one\n3 turns · 30,413 tokens reported/),
    );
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
    expect(within(users).getAllByText('Suspended')).toHaveLength(1);
    fireEvent.click(within(users).getByRole('button', { name: 'Show only one@example.edu' }));
    await waitFor(() => expect(reads()).toHaveLength(3));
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

  const chartDay = (date: string, input: number, hours = 24) => ({
    date,
    since: `${date}T00:00:00Z`,
    until: new Date(Date.parse(`${date}T00:00:00Z`) + hours * 3_600_000).toISOString(),
    usage: reporting(input, { run_count: 1 }),
  });
  async function inputTokens() {
    await loaded();
    fireEvent.click(screen.getByRole('button', { name: 'Input tokens' }));
  }
  const bar = (name: RegExp) =>
    within(screen.getByRole('region', { name: 'Input tokens per day' })).getByRole('link', { name })
      .firstElementChild as HTMLElement;

  it('draws each day in a legible ink, and the day read out above the chart in its own', async () => {
    answer(
      usage({ days: [chartDay('2026-09-03', 40_000), chartDay('2026-09-04', 20_000, 9)] }),
      usage(),
    );
    render(<AdminUsagePageComponent />);
    await inputTokens();
    const chart = screen.getByRole('region', { name: 'Input tokens per day' });
    const shown = () =>
      within(chart)
        .getAllByRole('link')
        .filter((link) => link.firstElementChild?.hasAttribute('data-shown'))
        .map((link) => link.getAttribute('aria-label'));
    // The latest day is read out until another is pointed at, and outlined as only part of a day so
    // far.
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
          { ...chartDay('2026-09-02', 500, 24), since: '2026-09-02T20:00:00Z' },
          chartDay('2026-09-03', 1_000_000),
          chartDay('2026-09-04', 0, 9),
        ],
      }),
      usage(),
    );
    render(<AdminUsagePageComponent />);
    await inputTokens();
    const empty = bar(/^Sep 4 \(part of the day\)/);
    expect(empty.style.height).toBe('0%');
    expect(empty.className).not.toMatch(/(?:^|\s)(?:bg|outline|border)-(?:muted|foreground)/);
    // A few tokens still draw the smallest bar, its outline inside its edge.
    const few = bar(/^Sep 2 \(part of the day\)/);
    expect(few.style.height).toBe('2%');
    expect(few).toHaveClass('outline-2', '-outline-offset-2', 'outline-muted');
    expect(few.className).not.toMatch(/(?:^|\s)border/);
  });

  it('says the value of each of a few days over its bar, and the highest of many', async () => {
    const days = Array.from({ length: 9 }, (_, day) =>
      chartDay(`2026-09-0${day + 1}`, (day + 1) * 10_000),
    );
    days[1].usage = aggregate({ run_count: 1, totals: null });
    days[2].usage = aggregate({ run_count: 0, totals: null });
    answer(usage({ days: days.slice(0, 8) }), usage());
    render(<AdminUsagePageComponent />);
    await inputTokens();
    const chart = () => screen.getByRole('region', { name: 'Input tokens per day' });
    const values = () =>
      within(chart())
        .getAllByRole('link')
        .map((day) => day.textContent);
    expect(values()).toEqual(['10K', '—', '0', '40K', '50K', '60K', '70K', '80K']);
    expect(within(chart()).getAllByText('80K')).toHaveLength(1);

    answer(usage({ days }), usage());
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(values()).toEqual(Array(9).fill('')));
    expect(within(chart()).getByText('90K')).toBeInTheDocument();
  });

  it('estimates what provided models cost, and says it is an estimate of those alone', async () => {
    const cost = (microusd: number, before: number): AdminUsageProvidedCost => ({
      first_day: '2026-09-03',
      last_day: '2026-09-10',
      cost_microusd: microusd,
      requests: 12,
      estimated_requests: 0,
      unpriced_requests: 0,
      by_user: { 'owner-one': 1_000_000 },
      by_model: { 'model-a': microusd },
      by_day: [],
      previous: {
        first_day: '2026-08-26',
        last_day: '2026-09-02',
        cost_microusd: before,
        requests: 10,
        unpriced_requests: 0,
      },
    });
    // The previous window's own record ends on Sep 3, a day this one counts too.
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
    const [first, second] = ranked(users);
    expect(first).toHaveTextContent('$1.0000');
    expect(second).toHaveTextContent('—');
  });

  it('draws the estimated cost of each day, where the answer has it', async () => {
    const provided: AdminUsageProvidedCost = {
      first_day: '2026-09-03',
      last_day: '2026-09-04',
      cost_microusd: 5_004_200,
      requests: 12,
      estimated_requests: 0,
      unpriced_requests: 0,
      by_user: {},
      by_model: {},
      by_day: [
        { date: '2026-09-03', cost_microusd: 5_000_000, requests: 9, unpriced_requests: 0 },
        { date: '2026-09-04', cost_microusd: 4_200, requests: 3, unpriced_requests: 0 },
      ],
      previous: {
        first_day: '2026-09-01',
        last_day: '2026-09-02',
        cost_microusd: 0,
        requests: 0,
        unpriced_requests: 0,
      },
    };
    answer(usage({ provided_cost: provided }), usage());
    render(<AdminUsagePageComponent />);
    await loaded();
    const chart = (name: string) => within(screen.getByRole('region', { name: `${name} per day` }));
    fireEvent.click(chart('Turns').getByRole('button', { name: 'Cost' }));
    const [first, second] = chart('Estimated cost').getAllByRole('link');
    expect(first).toHaveTextContent('$5.00');
    expect(first).toHaveAttribute('title', 'Sep 3: $5.00 estimated');
    expect(second).toHaveTextContent('<$0.01');
    expect(second).toHaveAttribute('title', 'Sep 4: $0.0042 estimated');
    expect(
      chart('Estimated cost').getByText('Sep 4 (whole UTC day) · <$0.01 estimated · 3 requests'),
    ).toBeInTheDocument();

    // A server older than this page sends the cost without its days.
    const { by_day: _days, ...older } = provided;
    answer(usage({ provided_cost: older as AdminUsageProvidedCost }), usage());
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => chart('Turns'));
    expect(chart('Turns').queryByRole('button', { name: 'Cost' })).toBeNull();
    expect(chart('Turns').getByRole('button', { name: 'Turns' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(headline('Estimated cost')).toHaveTextContent('$5.00');
  });

  describe('with requests that no price is known for', () => {
    /** So many of 12 requests, and of the 10 of the days before. */
    async function open(unpriced: number, before = 0) {
      const provided: AdminUsageProvidedCost = {
        first_day: '2026-09-03',
        last_day: '2026-09-10',
        cost_microusd: unpriced === 12 ? 0 : 1_250_000,
        requests: 12,
        estimated_requests: 0,
        unpriced_requests: unpriced,
        by_user: {},
        by_model: {},
        by_day: [],
        previous: {
          first_day: '2026-08-26',
          last_day: '2026-09-02',
          cost_microusd: before === 10 ? 0 : 1_000_000,
          requests: 10,
          unpriced_requests: before,
        },
      };
      answer(usage({ provided_cost: provided }), usage());
      render(<AdminUsagePageComponent />);
      await loaded();
      const figure = headline('Estimated cost');
      return { figure, note: figure.nextElementSibling as HTMLElement };
    }

    it('says that the cost is unknown where none has one, not that it is nothing', async () => {
      const { figure, note } = await open(12);
      expect(figure).toHaveTextContent(/^—$/);
      expect(note).toHaveTextContent('12 requests, no price');
      expect(note).toHaveTextContent('provided models');
      expect(note).not.toHaveTextContent('previous');
      expect(screen.queryByText(/^Not in the cost/)).toBeNull();
    });

    it('says how many the cost leaves out', async () => {
      const { figure, note } = await open(3);
      expect(figure).toHaveTextContent('$1.25');
      expect(note).toHaveTextContent('+25% from the previous 8 UTC days');
      expect(screen.getByText('Not in the cost: 3 requests without a price.')).toBeInTheDocument();
      expect(screen.getByText('Estimated cost')).toHaveAttribute(
        'title',
        expect.stringMatching(
          / 3 requests were for models without a listed price and add nothing\.$/,
        ),
      );
    });

    it('says in each ranking that its costs can be of a part, and only then', async () => {
      await open(3);
      for (const [title, noun] of [
        ['Users', 'user'],
        ['Models', 'model'],
      ]) {
        const ranking = within(screen.getByRole('region', { name: title }));
        fireEvent.click(ranking.getByRole('button', { name: `About ${title}` }));
        expect(await screen.findByRole('dialog')).toHaveTextContent(
          `The estimated cost of a ${noun} leaves out requests without a price`,
        );
        fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
        await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
      }
      cleanup();
      await open(0);
      expect(screen.queryByRole('button', { name: 'About Users' })).toBeNull();
    });

    it('compares it with no days before whose cost is unknown', async () => {
      const { figure, note } = await open(0, 10);
      expect(figure).toHaveTextContent('$1.25');
      expect(note).not.toHaveTextContent('previous');
      expect(note).toHaveTextContent('whole UTC days');
    });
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
          unpriced_requests: 0,
          by_user: {},
          by_model: {},
          by_day: [],
          previous: {
            first_day: '2026-08-26',
            last_day: '2026-09-02',
            cost_microusd: 0,
            requests: 0,
            unpriced_requests: 0,
          },
        },
      }),
    );
    render(<AdminUsagePageComponent />);
    await loaded();
    expect(screen.queryByText('Estimated cost')).not.toBeInTheDocument();
    expect(screen.queryByText('Est. cost')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Cost' })).not.toBeInTheDocument();
  });

  it('downloads each ranking as CSV, and says when the file holds only the rows shown', async () => {
    render(<AdminUsagePageComponent />);
    await loaded();
    const [selection] = reads();
    fireEvent.click(screen.getByRole('button', { name: 'Download users as CSV' }));
    const [blob, name] = vi.mocked(saveFile).mock.calls[0];
    expect(name).toBe(
      `usage-users-${selection.since!.slice(0, 10)}-to-${selection.until!.slice(0, 10)}.csv`,
    );
    expect((await blob.text()).split('\r\n').slice(0, 2)).toEqual([
      'User,Account status,Turns,Tokens,Input tokens,Output tokens,Share of selection (%)',
      'owner-one,,3,30413,30000,413,75',
    ]);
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
