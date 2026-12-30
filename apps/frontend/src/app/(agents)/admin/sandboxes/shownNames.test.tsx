// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { lookupAccounts } from '@/lib/api/accountLookup';
import type { AccountEntry } from '@/lib/api/accounts';
import { getAdminSandboxes } from '@/lib/api/adminSandboxes';
import { getComputeServers, type ComputeServerSnapshot } from '@/lib/api/compute';
import { getAdminOverview } from '@/lib/api/adminOverview';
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

/** A sandbox titled by its id. */
const sandbox = (id: string, user_id: string, host: string) =>
  adminSandbox(id, { title: id, user_id, host });

function account(id: string, user_name: string | null, email: string): AccountEntry {
  return {
    id,
    email,
    status: 'active',
    waitlist: { purpose: '' },
    identity: { user_name, label: email },
  } as AccountEntry;
}

function titles() {
  return within(screen.getByRole('table'))
    .getAllByRole('rowheader')
    .map((header) => within(header).getByRole('link').textContent);
}

const sortBy = (column: string) =>
  fireEvent.click(
    within(screen.getByRole('columnheader', { name: new RegExp(column) })).getByRole('button'),
  );

beforeEach(async () => {
  vi.mocked(getAdminOverview).mockResolvedValue(quietOverview());
  // Ids run against the names, and each email against its account's name.
  vi.mocked(lookupAccounts).mockResolvedValue({
    accounts: [
      account('id-1', 'Zoe', 'a@example.edu'),
      account('id-2', null, 'mia@example.edu'),
      account('id-3', 'Ada', 'z@example.edu'),
    ],
  });
  vi.mocked(getComputeServers).mockResolvedValue({
    allocations: [
      { id: 'one', name: 'web-10' },
      { id: 'two', name: 'web-2' },
    ],
    hosts: [
      { host: 'compute-1', allocation_id: 'one' },
      { host: 'compute-2', allocation_id: 'two' },
    ],
  } as ComputeServerSnapshot);
  vi.mocked(getAdminSandboxes).mockResolvedValue({
    sandboxes: [
      sandbox('owned-1', 'id-1', 'compute-1'),
      sandbox('owned-2', 'id-2', 'kettle'),
      sandbox('owned-3', 'id-3', 'compute-2'),
    ],
    next_cursor: null,
    total_count: 3,
    observed_at: NOW,
  });
  window.history.replaceState(null, '', '/admin/sandboxes');
  render(<AdminSandboxesPage />);
  await screen.findByText('Ada');
  await screen.findByRole('link', { name: 'web-2' });
});
afterEach(cleanup);

it('sorts owners by the name in the Owner column', () => {
  sortBy('Owner');
  expect(titles()).toEqual(['owned-3', 'owned-2', 'owned-1']);
  sortBy('Owner');
  expect(titles()).toEqual(['owned-1', 'owned-2', 'owned-3']);
});

it('sorts servers by the name in the Server column, one with no name by its id', () => {
  sortBy('Server');
  expect(titles()).toEqual(['owned-2', 'owned-3', 'owned-1']);
  sortBy('Server');
  expect(titles()).toEqual(['owned-1', 'owned-3', 'owned-2']);
});

it.each(['ada', 'z@example.edu'])('finds a sandbox by %s, shown for its owner', async (query) => {
  fireEvent.change(screen.getByRole('searchbox', { name: 'Search sandboxes' }), {
    target: { value: query },
  });
  await waitFor(() => expect(titles()).toEqual(['owned-3']));
});
