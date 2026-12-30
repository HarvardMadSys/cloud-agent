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

import type { AdminUsage } from '@/lib/api/adminUsage';
import { APIError } from '@/lib/utils/errors';

vi.mock('next/navigation', async () =>
  (await import('../searchParamsTestFixtures')).navigationMock(),
);
vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-1',
}));
vi.mock('@/lib/api/adminUsage', () => ({ getAdminUsage: vi.fn() }));

import { getAdminUsage } from '@/lib/api/adminUsage';
import AdminUsagePageComponent from './page';
import { chooseOption } from '@/components/ui/__tests__/select';
import { search } from '../searchParamsTestFixtures';
import {
  aggregate,
  answer,
  breakdown,
  headline,
  loaded,
  params,
  ranked,
  reads,
  reporting,
  usage,
} from './usageTestFixtures';

const DAY_MS = 86_400_000;
beforeEach(() => {
  vi.clearAllMocks();
  search.value = '';
  vi.mocked(getAdminUsage).mockResolvedValue(usage());
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('admin usage page held to one user', () => {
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
    vi.mocked(getAdminUsage).mockImplementation(async ({ user_id }) => (user_id ? part : usage()));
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

  it('gives the focus back to a model when all filters are cleared', async () => {
    search.value = `${window}&model=model-a&repo=org%2Frepo`;
    render(<AdminUsagePageComponent />);
    await loaded();
    const clear = screen.getByRole('button', { name: 'Clear filters' });
    clear.focus();
    fireEvent.click(clear);
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Show only model-a' })).toHaveFocus(),
    );
  });

  it.each([
    ['names something without a row', 'repo=org%2Frepo', 'Repository'],
    ['names a user without a row in the answer', 'user_id=owner-gone', 'User'],
  ])('gives the focus to the period when the last filter %s', async (_, filter, name) => {
    search.value = `${window}&${filter}`;
    render(<AdminUsagePageComponent />);
    await loaded();
    const remove = await screen.findByRole('button', { name: `Remove the filter ${name}` });
    remove.focus();
    fireEvent.click(remove);
    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: 'Turn created' })).toHaveFocus(),
    );
  });

  it('draws the part alone while all turns are of a time before any was made', async () => {
    const summary = aggregate({ run_count: 0, totals: null });
    const none = usage({ summary, by_user: breakdown([]), by_model: breakdown([]) });
    vi.mocked(getAdminUsage).mockImplementation(async ({ user_id }) => (user_id ? part : none));
    render(<AdminUsagePageComponent />);
    await loaded();
    expect(document.querySelector('[data-outline]')).toBeNull();
    expect(document.querySelector('[data-part]')).toBeNull();
    expect(ranked(users())).toHaveLength(1);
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
    vi.mocked(getAdminUsage).mockImplementation(async ({ user_id }) => (user_id ? part : usage()));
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
