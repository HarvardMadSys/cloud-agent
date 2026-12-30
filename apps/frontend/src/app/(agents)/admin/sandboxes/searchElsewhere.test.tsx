// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { getAdminOverview } from '@/lib/api/adminOverview';
import { getAdminSandboxes, type AdminSandbox } from '@/lib/api/adminSandboxes';
import { APIError } from '@/lib/utils/errors';
import { quietOverview } from '@/test/adminOverview';
import { adminSandbox, SANDBOX_OBSERVED_AT as NOW } from '@/test/adminSandboxes';

import AdminSandboxesPage from './page';

vi.mock('next/navigation', async (importOriginal) => ({
  ...(await importOriginal<typeof import('next/navigation')>()),
  useSearchParams: () => new URLSearchParams(window.location.search),
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({
    revision: 1,
    definitions: [],
    values: {},
    secret_configured: {},
    setup: { required: false, groups: [], bootstrap_missing: [] },
  }),
}));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({
    state: {
      user: { id: 'admin-one', agent_access: { allowed: true, permissions: ['agent.admin'] } },
    },
  }),
}));
vi.mock('@/lib/api/adminOverview');
vi.mock('@/lib/api/adminSandboxes', () => ({ getAdminSandboxes: vi.fn() }));

type Filters = NonNullable<Parameters<typeof getAdminSandboxes>[0]>;
/** Every sandbox is asked for, and not only how many there are. */
const everything = (filters?: Filters) =>
  filters?.state === 'all' && filters.include_archived && filters.limit !== 1;

const FLEET: AdminSandbox[] = [
  adminSandbox('one', { title: 'Fix login' }),
  adminSandbox('two', { title: 'Write report' }),
  adminSandbox('three', { title: 'Fix login page', state: 'stopped' }),
  adminSandbox('four', { title: 'Report bugs', state: 'stopped' }),
  adminSandbox('five', { title: 'Report late', state: 'stopped' }),
  adminSandbox('six', { title: 'Report lost', state: 'lost' }),
  adminSandbox('seven', { title: 'Old report', state: 'stopped', archived_at: NOW }),
];

const search = (value: string) =>
  fireEvent.change(screen.getByRole('searchbox', { name: 'Search sandboxes' }), {
    target: { value },
  });
const titles = () =>
  within(screen.getByRole('table'))
    .getAllByRole('rowheader')
    .map((header) => within(header).getByRole('link').textContent);
const chosen = () =>
  within(screen.getByRole('group', { name: 'Show' })).getByRole('button', { pressed: true });

beforeEach(async () => {
  vi.clearAllMocks();
  window.history.replaceState(null, '', '/admin/sandboxes');
  vi.mocked(getAdminOverview).mockResolvedValue(quietOverview());
  vi.mocked(getAdminSandboxes).mockImplementation(async (filters = {}) => {
    const { state = 'running', include_archived } = filters;
    const sandboxes = FLEET.filter(
      (row) => (state === 'all' || row.state === state) && (include_archived || !row.archived_at),
    );
    return { sandboxes, next_cursor: null, total_count: sandboxes.length, observed_at: NOW };
  });
  render(<AdminSandboxesPage />);
  await act(async () => {});
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('says under which tab a search has a match that this one has not, and leads there', async () => {
  search('login page');
  expect(await screen.findByText('No sandboxes match')).toBeInTheDocument();
  fireEvent.click(await screen.findByRole('button', { name: '1 under Stopped' }));
  await waitFor(() => expect(titles()).toEqual(['Fix login page']));
  expect(chosen()).toHaveTextContent(/^Stopped/);
  // The search stays, and nothing else has a match now.
  expect(screen.getByRole('searchbox', { name: 'Search sandboxes' })).toHaveValue('login page');
  await waitFor(() => expect(screen.queryByRole('button', { name: / under / })).toBeNull());
});

it('says it beside the count too, with those that no tab has', async () => {
  search('report');
  await waitFor(() => expect(titles()).toEqual(['Write report']));
  const count = screen.getByText(/^1 of 2 sandboxes/, { selector: '[role=status]' });
  await waitFor(() =>
    expect(count).toHaveTextContent(
      '1 of 2 sandboxes · 2 under Stopped · 1 in another state · 1 under Removed',
    ),
  );
  fireEvent.click(within(count).getByRole('button', { name: '1 under Removed' }));
  await waitFor(() => expect(titles()).toEqual(['Old report']));
  expect(chosen()).toHaveTextContent(/^Removed/);
  fireEvent.click(await screen.findByRole('button', { name: '1 in another state' }));
  await waitFor(() => expect(titles()).toContain('Report lost'));
});

it('says that no tab has a match, and reads the others for a search alone', async () => {
  const reads = () =>
    vi.mocked(getAdminSandboxes).mock.calls.filter(([filters]) => everything(filters)).length;
  expect(reads()).toBe(0);
  search('nothing such');
  expect(await screen.findByText('None under the other tabs.')).toBeInTheDocument();
  search('nothing at all');
  await act(async () => {});
  expect(reads()).toBe(1);
});

it('says when the others cannot be searched, until Refresh reads them', async () => {
  const answer = vi.mocked(getAdminSandboxes).getMockImplementation()!;
  vi.mocked(getAdminSandboxes).mockImplementation(async (filters, signal) => {
    if (everything(filters)) throw new APIError('SERVER_ERROR', 'boom', 500);
    return answer(filters, signal);
  });
  search('login page');
  expect(await screen.findByText('The other tabs could not be searched.')).toBeInTheDocument();
  vi.mocked(getAdminSandboxes).mockImplementation(answer);
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
  expect(await screen.findByRole('button', { name: '1 under Stopped' })).toBeInTheDocument();
});

it('searches what the list of the removed ones has read, and reads nothing beside it', async () => {
  const reads = () =>
    vi.mocked(getAdminSandboxes).mock.calls.filter(([filters]) => everything(filters)).length;
  const show = within(screen.getByRole('group', { name: 'Show' }));
  fireEvent.click(show.getByRole('button', { name: /^Removed/ }));
  await waitFor(() => expect(titles()).toEqual(['Old report']));
  const before = reads();
  search('login');
  expect(await screen.findByRole('button', { name: '1 under Running' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '1 under Stopped' })).toBeInTheDocument();
  await act(async () => {});
  expect(reads()).toBe(before);
});
