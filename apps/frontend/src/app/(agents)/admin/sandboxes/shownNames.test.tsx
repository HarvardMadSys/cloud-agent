// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { lookupAccounts } from '@/lib/api/accountLookup';
import type { AccountEntry } from '@/lib/api/accounts';
import { getAdminSandboxes, type AdminSandbox } from '@/lib/api/adminSandboxes';
import { getComputeServers, type ComputeServerSnapshot } from '@/lib/api/compute';
import { SANDBOX_DEFAULTS } from '@/test/adminSandboxes';
import { SandboxResults } from './SandboxResults';

vi.mock('@/lib/api/adminSandboxes', () => ({ getAdminSandboxes: vi.fn() }));

const NOW = '2026-10-10T10:00:00Z';

/** A sandbox titled by its id. */
function sandbox(id: string, user_id: string, host: string): AdminSandbox {
  return {
    ...SANDBOX_DEFAULTS,
    id,
    state: 'running',
    origin_thread_id: `thread/${id}`,
    title: id,
    repo: 'org/repo',
    project_name: null,
    project_repositories: [],
    user_id,
    host,
    container_id: `container-${id}`,
    container_name: `name-${id}`,
    runtime_id: 'codex',
    runtime_version: '1.2.3',
    execution_profile: 'trusted-v1',
    memory_limit: '4g',
    cpu_limit: '2',
    member_count: 1,
    active_attempt_count: 0,
    created_at: NOW,
    last_activity_at: NOW,
    idle_deadline: NOW,
    updated_at: NOW,
    host_last_heartbeat_at: NOW,
  };
}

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
    .map((header) => within(header).getByRole('button').textContent);
}

const sortBy = (column: string) =>
  fireEvent.click(screen.getByRole('button', { name: `Sort by ${column}` }));

beforeEach(async () => {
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
  render(<SandboxResults onDenied={vi.fn()} />);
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

it('sorts hosts by the name in the Host column, a host with no server by its id', () => {
  sortBy('Host');
  expect(titles()).toEqual(['owned-2', 'owned-3', 'owned-1']);
  sortBy('Host');
  expect(titles()).toEqual(['owned-1', 'owned-3', 'owned-2']);
});

it.each(['ada', 'z@example.edu'])('finds a sandbox by %s, shown for its owner', (query) => {
  fireEvent.change(screen.getByRole('searchbox', { name: 'Search sandboxes' }), {
    target: { value: query },
  });
  expect(titles()).toEqual(['owned-3']);
});
