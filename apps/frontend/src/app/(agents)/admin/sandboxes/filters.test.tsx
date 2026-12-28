// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// The Sandboxes page keeps its filters in the address bar, as Teams and People
// do: Back from a sandbox, a reload or a shared link opens the same list.
// Activity's sandboxes level keeps its own, since its address bar is Activity's.

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { chooseOption } from '@/components/ui/__tests__/select';
import { getAdminSandboxes, type AdminSandbox } from '@/lib/api/adminSandboxes';
import { SANDBOX_DEFAULTS } from '@/test/adminSandboxes';

import {
  DEFAULT_SANDBOX_FILTERS,
  queryFromSandboxFilters,
  sandboxFiltersFromQuery,
} from './filters';
import { selectSandboxes } from './inventory';
import AdminSandboxesPage from './page';
import { SandboxResults } from './SandboxResults';

vi.mock('next/navigation', async (importOriginal) => ({
  ...(await importOriginal<typeof import('next/navigation')>()),
  useSearchParams: () => new URLSearchParams(window.location.search),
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
      user: {
        id: 'admin-one',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    },
  }),
}));
vi.mock('@/lib/api/adminSandboxes', () => ({
  archiveAdminSandbox: vi.fn(),
  deleteAdminSandbox: vi.fn(),
  getAdminSandboxes: vi.fn(),
  getAdminSandbox: vi.fn(),
  restoreAdminSandbox: vi.fn(),
  stopAdminSandbox: vi.fn(),
}));

const observedAt = '2026-10-10T10:00:00Z';

function sandbox(id: string, overrides: Partial<AdminSandbox> = {}): AdminSandbox {
  return {
    ...SANDBOX_DEFAULTS,
    id,
    state: 'running',
    origin_thread_id: `thread/${id}`,
    title: `Session ${id}`,
    repo: `org/${id}`,
    project_name: null,
    project_repositories: [],
    user_id: `owner-${id}`,
    host: 'host-one',
    container_id: `${id}-container-id`,
    container_name: `${id}-container`,
    runtime_id: 'codex',
    runtime_version: '1.2.3',
    execution_profile: 'trusted-v1',
    memory_limit: '4g',
    cpu_limit: '2',
    member_count: 1,
    active_attempt_count: 1,
    created_at: '2026-10-10T09:00:00Z',
    last_activity_at: '2026-10-10T09:59:00Z',
    idle_deadline: '2026-10-10T10:15:00Z',
    updated_at: '2026-10-10T09:59:50Z',
    host_last_heartbeat_at: observedAt,
    ...overrides,
  };
}

const ROWS = [
  sandbox('alpha'),
  sandbox('bravo', { host: 'host-two', active_attempt_count: 0 }),
  sandbox('charlie', { host: 'host-two', active_attempt_count: 0 }),
];
const CHOSEN = '?state=all&q=bravo&host=host-two&activity=idle&sort=owner&order=desc&archived=1';

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(getAdminSandboxes).mockResolvedValue({
    sandboxes: ROWS,
    next_cursor: null,
    total_count: ROWS.length,
    observed_at: observedAt,
  });
  window.history.replaceState(null, '', '/admin/sandboxes');
});
afterEach(() => cleanup());

describe('the Sandboxes page’s filters', () => {
  it('are kept in the address bar', async () => {
    render(<AdminSandboxesPage />);
    expect(await screen.findByText('Showing 3 of 3 sandboxes.')).toBeInTheDocument();

    chooseOption(screen.getByRole('combobox', { name: 'Sandbox state' }), 'All states');
    await screen.findByText('Showing 3 of 3 sandboxes.');
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search sandboxes' }), {
      target: { value: 'bravo' },
    });
    chooseOption(screen.getByRole('combobox', { name: 'Sandbox host' }), 'host-two');
    chooseOption(screen.getByRole('combobox', { name: 'Sandbox activity' }), 'Idle');
    chooseOption(screen.getByRole('combobox', { name: 'Sort sandboxes' }), 'Owner');
    fireEvent.click(screen.getByRole('button', { name: 'Sort descending' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Include removed sandboxes' }));
    await waitFor(() => expect(window.location.search).toBe(CHOSEN));
  });

  it('open as the address bar holds them, as on Back from a sandbox', async () => {
    window.history.replaceState(null, '', `/admin/sandboxes${CHOSEN}`);
    render(<AdminSandboxesPage />);

    expect(await screen.findByText('Showing 1 of 3 sandboxes.')).toBeInTheDocument();
    expect(getAdminSandboxes).toHaveBeenLastCalledWith(
      { limit: 200, state: 'all', include_archived: true, sync: true },
      expect.any(AbortSignal),
    );
    expect(screen.getByRole('combobox', { name: 'Sandbox state' })).toHaveTextContent('All states');
    expect(screen.getByRole('searchbox', { name: 'Search sandboxes' })).toHaveValue('bravo');
    expect(screen.getByRole('combobox', { name: 'Sandbox host' })).toHaveTextContent('host-two');
    expect(screen.getByRole('combobox', { name: 'Sandbox activity' })).toHaveTextContent('Idle');
    expect(screen.getByRole('combobox', { name: 'Sort sandboxes' })).toHaveTextContent('Owner');
    expect(screen.getByRole('button', { name: 'Sort ascending' })).toHaveTextContent('Descending');
    expect(screen.getByRole('checkbox', { name: 'Include removed sandboxes' })).toBeChecked();
  });

  it('leave out every default, and read a value the page does not offer as its default', () => {
    expect(queryFromSandboxFilters(DEFAULT_SANDBOX_FILTERS)).toBe('');
    expect(queryFromSandboxFilters(sandboxFiltersFromQuery(CHOSEN))).toBe(CHOSEN.slice(1));
    expect(
      sandboxFiltersFromQuery('state=gone&activity=busy&sort=size&order=sideways&archived=yes'),
    ).toEqual(DEFAULT_SANDBOX_FILTERS);
    // A sort's own direction is its default, and is left out.
    expect(sandboxFiltersFromQuery('sort=created').sort).toEqual({
      key: 'created',
      direction: 'desc',
    });
  });
});

it('searches the sandboxes of an API too old to tell their projects', () => {
  const observations = ROWS.map(({ project_name: _name, project_repositories: _all, ...row }) => ({
    sandbox: row as AdminSandbox,
    observedAtMs: Date.parse(observedAt),
  }));
  const found = selectSandboxes(
    observations,
    { search: 'org/bravo', host: '', activity: 'all' },
    { key: 'id', direction: 'asc' },
  );
  expect(found.map(({ sandbox }) => sandbox.id)).toEqual(['bravo']);
});

describe('the sandboxes level of Activity', () => {
  it('keeps its filters to itself, out of Activity’s address bar', async () => {
    window.history.replaceState(null, '', '/admin/conversations?level=sandboxes');
    render(<SandboxResults onDenied={() => {}} />);
    await screen.findByText('Showing 3 of 3 sandboxes.');

    fireEvent.change(screen.getByRole('searchbox', { name: 'Search sandboxes' }), {
      target: { value: 'bravo' },
    });
    expect(await screen.findByText('Showing 1 of 3 sandboxes.')).toBeInTheDocument();
    expect(window.location.search).toBe('?level=sandboxes');
  });
});
