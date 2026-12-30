// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({
    revision: 1,
    definitions: [
      {
        key: 'accounts.session_ttl_days',
        label: 'Sign in again after',
        former_label: 'Session lifetime (days)',
        unit: 'days',
        description: '',
        category: 'Accounts',
        kind: 'integer',
        default: 30,
        secret: false,
      },
    ],
    values: {},
    secret_configured: {},
    setup: { required: false, groups: [], bootstrap_missing: [] },
  }),
}));

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AccountEntry } from '@/lib/api/accounts';
import { lookupAccounts } from '@/lib/api/accountLookup';
import type { AdminAuditLogEntry, AdminAuditLogResponse } from '@/lib/api/admin';
import { openSelect } from '@/components/ui/__tests__/select';
import { inTimeZone } from '@/test/timeZone';

vi.mock('next/navigation', async () =>
  (await import('../searchParamsTestFixtures')).navigationMock(),
);
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'u-me' } } }),
}));
vi.mock('@/lib/api/admin', () => ({
  listAdminAuditLog: vi.fn(),
  getAgentRunnerHosts: vi.fn(),
}));
vi.mock('@/lib/api/compute', () => ({
  getComputeServers: async () => ({
    allocations: [{ id: 'allocation-1', name: 'hazel' }],
    hosts: [{ host: 'compute-1', allocation_id: 'allocation-1' }],
  }),
  getComputeConnections: async () => ({
    connections: [{ id: 'conn-key', name: 'Lab key', provider_id: 'existing_ssh' }],
  }),
}));
vi.mock('@/lib/saveFile', () => ({ saveFile: vi.fn() }));

import { getAgentRunnerHosts, listAdminAuditLog } from '@/lib/api/admin';
import { saveFile } from '@/lib/saveFile';

import { followAddressBar, search } from '../searchParamsTestFixtures';
import AdminAuditLogPage from './page';

const list = vi.mocked(listAdminAuditLog);
const pool = vi.mocked(getAgentRunnerHosts);
const save = vi.mocked(saveFile);

function entry(id: number, over: Partial<AdminAuditLogEntry> = {}): AdminAuditLogEntry {
  return {
    id,
    action: 'agent.runner_host.drain',
    category: 'servers',
    kind: 'change',
    actor_id: 'admin:u-me',
    actor_type: 'admin',
    actor_account_id: 'u-me',
    actor_label: 'me',
    actor_deleted: false,
    actor_erased: false,
    actor_token: null,
    admin_ip: '203.0.113.9',
    target_user_id: null,
    subject_label: null,
    subject_deleted: false,
    subject_erased: false,
    target_type: 'host',
    target_id: 'runner-b',
    target_label: null,
    details: { host: 'runner-b' },
    success: true,
    outcome: 'applied',
    result: null,
    result_at: null,
    progress_at: null,
    reason: null,
    created_at: new Date(Date.now() - 120_000).toISOString(),
    ...over,
  };
}

const ON_GPU_NODE = { target_id: 'gpu-node-a', details: { host: 'gpu-node-a' } };

function page(
  entries: AdminAuditLogEntry[],
  next: number | null = null,
  failures = 0,
): AdminAuditLogResponse {
  return { entries, next_before: next, write_failures: { count: failures, latest_at: null } };
}

const FIRST = {
  category: null,
  actors: 'people',
  user: null,
  target: null,
  setting: null,
  action: null,
  actor: null,
  targetText: null,
  q: null,
  since: null,
  until: null,
  before: null,
};

beforeEach(() => {
  followAddressBar();
  window.history.replaceState(null, '', '/admin/audit');
  save.mockReset();
  list.mockReset().mockResolvedValue(page([]));
  pool.mockReset().mockResolvedValue({
    host_settings_revision: 0,
    hosts: [],
    active_host: null,
    runtime_versions: {},
    observed_at: null,
    host_setting_definitions: [
      {
        key: 'agent_timeout_s',
        env: 'AGENT_TIMEOUT_S',
        label: 'Longest turn',
        description: '',
        unit: 'seconds',
        default: 3600,
        minimum: 60,
        maximum: 86400,
        scope: 'runner',
        guide: '',
      },
    ],
    execution_profile: 'untrusted-kata-v1',
    host_settings: {},
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const records = () => screen.getAllByRole('row').slice(1);
/** What the open entry has under `label`. */
const fact = (label: string) =>
  within(screen.getByRole('dialog')).getByText(label, { selector: 'dt' })
    .nextElementSibling as HTMLElement;
const choose = (label: string, option: string) =>
  fireEvent.click(
    within(openSelect(screen.getByRole('combobox', { name: label }))).getByRole('option', {
      name: option,
    }),
  );
function openFilters() {
  fireEvent.click(screen.getByRole('button', { name: /^Filter/ }));
  return within(screen.getByRole('dialog', { name: 'Filter' }));
}
const clearFilters = () => fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
const openRow = async (name: RegExp) =>
  fireEvent.click(await screen.findByRole('button', { name }));

describe('admin Audit log', () => {
  it('shows each change as what, who, why and when', async () => {
    const noon = new Date();
    noon.setDate(noon.getDate() - 1);
    noon.setHours(12, 5, 0, 0);
    list.mockResolvedValue(
      page([
        entry(3, {
          action: 'agent.host_settings.set',
          category: 'settings',
          details: { changes: { agent_timeout_s: { previous: 3600, value: 7200 } } },
          reason: 'Long builds',
          created_at: noon.toISOString(),
        }),
        entry(2, {
          actor_id: 'admin:01KQGM0E6VEG598F',
          actor_account_id: '01KQGM0E6VEG598F',
          actor_label: 'juncheng',
        }),
        entry(1, { action: 'agent.runner_host.forget', outcome: 'failed' }),
      ]),
    );
    render(<AdminAuditLogPage />);

    expect(
      await screen.findByRole('button', { name: 'Changed Longest turn for all servers' }),
    ).toBeVisible();
    expect(screen.getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual([
      'What',
      'By',
      'Note',
      'When',
    ]);
    const rows = records();
    const [who, note, when] = within(rows[0]).getAllByRole('cell');
    expect(within(rows[0]).getByText('1 h → 2 h')).toBeInTheDocument();
    expect(within(who).getByText('You')).toBeInTheDocument();
    expect(note).toHaveTextContent('Long builds');
    expect(when).toHaveTextContent('Yesterday, 12:05');
    // What went as it says is not said again.
    expect(within(rows[0]).queryByText('Done')).not.toBeInTheDocument();
    // The end of the id tells apart accounts made together.
    const [other] = within(rows[1]).getAllByRole('cell');
    expect(within(other).getByText('juncheng')).toBeInTheDocument();
    expect(within(other).getByText('…EG598F')).toBeInTheDocument();
    expect(within(rows[1]).getByText('Paused new work on runner-b')).toBeInTheDocument();
    expect(within(rows[2]).getByText('Failed')).toBeInTheDocument();
    expect(list).toHaveBeenCalledWith(FIRST, expect.anything());
  });

  it('names a server as the rest of the console does, with its id in the entry', async () => {
    const host = { target_id: 'compute-1', details: { host: 'compute-1' } };
    list.mockResolvedValue(page([entry(1, host)]));
    render(<AdminAuditLogPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Paused new work on hazel' }));
    const drawer = within(screen.getByRole('dialog', { name: 'Paused new work on hazel' }));
    expect(drawer.getByText('host compute-1')).toBeInTheDocument();
  });

  it('names the SSH key that a change is about, which the log has only the ID of', async () => {
    const key = {
      action: 'agent.compute.ssh_key.set',
      target_type: 'setting',
      target_id: 'ssh_connection_id',
      details: { changes: { ssh_connection_id: { previous: null, value: 'conn-key' } } },
    };
    list.mockResolvedValue(page([entry(1, key)]));
    render(<AdminAuditLogPage />);
    expect(await screen.findByText('SSH key: Not set → Lab key')).toBeInTheDocument();
    await openRow(/^Changed the SSH key new servers sign in with$/);
    expect(fact('After')).toHaveTextContent(/^Lab key$/);
    expect(screen.getByRole('dialog')).toHaveTextContent('conn-key');
  });

  it('asks for one kind of change at a time', async () => {
    list.mockResolvedValueOnce(page([entry(2)]));
    list.mockResolvedValueOnce(
      page([entry(9, { action: 'agent.database.query', details: { table: 'agent_jobs' } })]),
    );
    render(<AdminAuditLogPage />);
    await screen.findByText('Paused new work on runner-b');

    fireEvent.click(screen.getByRole('button', { name: 'Data access' }));

    expect(await screen.findByText('Queried database table agent_jobs')).toBeInTheDocument();
    expect(screen.queryByText('Paused new work on runner-b')).not.toBeInTheDocument();
    expect(list).toHaveBeenLastCalledWith(
      { ...FIRST, category: 'sensitive_access' },
      expect.anything(),
    );
    expect(screen.getByRole('button', { name: 'Data access' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('pages back through older changes', async () => {
    list.mockResolvedValueOnce(page([entry(5)], 5));
    list.mockResolvedValueOnce(page([entry(4, { action: 'agent.runner_host.undrain' })]));
    render(<AdminAuditLogPage />);
    await screen.findByText('Paused new work on runner-b');

    fireEvent.click(screen.getByRole('button', { name: 'Show more entries' }));

    expect(await screen.findByText('Resumed new work on runner-b')).toBeInTheDocument();
    expect(screen.getByText('Paused new work on runner-b')).toBeInTheDocument();
    expect(list).toHaveBeenLastCalledWith({ ...FIRST, before: 5 }, expect.anything());
    expect(screen.queryByRole('button', { name: 'Show more entries' })).not.toBeInTheDocument();
  });

  it('reads the page that failed again on Retry, and keeps the older changes already read', async () => {
    list.mockResolvedValueOnce(page([entry(5)], 5));
    list.mockResolvedValueOnce(page([entry(4, { action: 'agent.runner_host.undrain' })], 4));
    list.mockRejectedValueOnce(new Error('Service unavailable'));
    render(<AdminAuditLogPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Show more entries' }));
    await screen.findByText('Resumed new work on runner-b');
    fireEvent.click(screen.getByRole('button', { name: 'Show more entries' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Service unavailable');

    list.mockResolvedValueOnce(page([entry(3)]));
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.getAllByText('Paused new work on runner-b')).toHaveLength(2));
    expect(list).toHaveBeenLastCalledWith({ ...FIRST, before: 4 }, expect.anything());
    expect(screen.getByText('Resumed new work on runner-b')).toBeInTheDocument();
  });

  it('counts the last hours from the newest read, in later pages and in the export too', async () => {
    const start = Date.now();
    const hours = (count: number) =>
      vi.spyOn(Date, 'now').mockReturnValue(start + count * 3_600_000);
    const dayBefore = (count: number) => new Date(start + (count - 24) * 3_600_000).toISOString();
    const more = () => fireEvent.click(screen.getByRole('button', { name: 'Show more entries' }));
    hours(0);
    search.value = 'period=24h';
    list.mockImplementation(async (query) => page([entry(query?.before ? 4 : 5)], 5));
    render(<AdminAuditLogPage />);
    await screen.findByText('Paused new work on runner-b');

    hours(30);
    more();
    const asked = { ...FIRST, since: dayBefore(0), before: 5 };
    await waitFor(() => expect(list).toHaveBeenLastCalledWith(asked, expect.anything()));

    fireEvent.click(screen.getByRole('button', { name: /^Refresh/ }));
    const again = { ...FIRST, since: dayBefore(30) };
    await waitFor(() => expect(list).toHaveBeenLastCalledWith(again, expect.anything()));
    await waitFor(() => expect(records()).toHaveLength(1));
    hours(40);
    more();
    const later = { ...again, before: 5 };
    await waitFor(() => expect(list).toHaveBeenLastCalledWith(later, expect.anything()));
    await waitFor(() => expect(records()).toHaveLength(2));

    list.mockResolvedValue(page([entry(5)]));
    fireEvent.click(screen.getByRole('button', { name: 'Export' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Export CSV' }));
    await screen.findByText(/Exported 1 row/);
    expect(list).toHaveBeenLastCalledWith({ ...again, limit: 100 }, expect.anything());
  });

  it('opens an entry with everything recorded about it, and keeps it in the address', async () => {
    list.mockResolvedValue(
      page([
        entry(7, {
          target_user_id: 'user-7',
          subject_label: 'alice@example.com',
          outcome: 'refused',
        }),
      ]),
    );
    render(<AdminAuditLogPage />);
    const row = await screen.findByRole('button', { name: /Paused new work on runner-b/ });
    expect(screen.queryByText('203.0.113.9')).not.toBeInTheDocument();
    row.focus();
    fireEvent.click(row);

    const drawer = within(screen.getByRole('dialog', { name: 'Paused new work on runner-b' }));
    expect(window.location.search).toBe('?entry=7');
    expect(fact('Result')).toHaveTextContent('Refused');
    expect(fact('Action')).toHaveTextContent('agent.runner_host.drain');
    expect(fact('Address')).toHaveTextContent('203.0.113.9');
    expect(fact('Note')).toHaveTextContent('None');
    expect(fact('Entry')).toHaveTextContent('#7');
    expect(fact('On')).toHaveTextContent('host runner-b');
    expect(drawer.getByText('user-7')).toBeInTheDocument();
    expect(drawer.getByRole('link', { name: 'Show only this account' })).toHaveAttribute(
      'href',
      '/admin/audit?user=user-7',
    );
    expect(drawer.getByRole('link', { name: 'Show only this' })).toHaveAttribute(
      'href',
      '/admin/audit?target_type=host&target_id=runner-b',
    );
    const raw = drawer.getByText(/"host": "runner-b"/);
    expect(raw).not.toBeVisible();
    fireEvent.click(drawer.getByText('As recorded'));
    expect(raw).toBeVisible();

    fireEvent.click(drawer.getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await waitFor(() => expect(window.location.search).toBe(''));
    expect(row).toHaveFocus();
    // Neither opening nor closing it reads the list again.
    expect(list).toHaveBeenCalledOnce();
  });

  it('shows the next entry in the open drawer with j, which gives the focus to its row', async () => {
    list.mockResolvedValue(page([entry(7), entry(6, { action: 'agent.runner_host.undrain' })]));
    render(<AdminAuditLogPage />);
    await openRow(/^Paused new work/);
    fireEvent.keyDown(document.activeElement!, { key: 'j' });
    expect(screen.getByRole('dialog', { name: 'Resumed new work on runner-b' })).toBeVisible();
    expect(window.location.search).toBe('?entry=6');
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.getByRole('button', { name: /^Resumed/ })).toHaveFocus();
    await waitFor(() => expect(window.location.search).toBe(''));
  });

  describe('a link to an entry', () => {
    const alone = { actors: 'all', before: 8, limit: 1 };
    const answer = (one: AdminAuditLogResponse | Error) =>
      list.mockImplementation(async (query) => {
        if (query?.limit !== 1) return page([entry(900)]);
        if (one instanceof Error) throw one;
        return one;
      });

    it('opens it, also where the list has not come to it', async () => {
      search.value = 'entry=7&category=accounts';
      answer(page([entry(7, { action: 'agent.runner_host.forget' })]));
      render(<AdminAuditLogPage />);
      expect(screen.getByRole('dialog', { name: 'Entry #7' })).toBeVisible();
      expect(await screen.findByRole('dialog', { name: 'Forgot runner-b' })).toBeVisible();
      expect(list).toHaveBeenCalledWith(alone, expect.anything());
      expect(list).toHaveBeenCalledWith({ ...FIRST, category: 'accounts' }, expect.anything());
    });

    it('names what it was about, and gives the focus to the first row once closed', async () => {
      search.value = 'entry=7';
      const about = { target_type: 'account', target_id: 'acct-7', target_label: 'Kit Rowan' };
      answer(page([entry(7, about)]));
      render(<AdminAuditLogPage />);
      await screen.findByRole('dialog', { name: 'Paused new work on runner-b' });
      expect(fact('On')).toHaveTextContent('Kit Rowan');
      expect(fact('On')).toHaveTextContent('account acct-7');
      fireEvent.click(screen.getByRole('button', { name: 'Close' }));
      expect(screen.getByRole('button', { name: /^Paused new work/ })).toHaveFocus();
    });

    it('gives the focus to the heading where the list has no rows', async () => {
      search.value = 'entry=7';
      list.mockImplementation(async (query) => page(query?.limit === 1 ? [entry(7)] : []));
      render(<AdminAuditLogPage />);
      await screen.findByRole('dialog', { name: 'Paused new work on runner-b' });
      fireEvent.click(screen.getByRole('button', { name: 'Close' }));
      expect(screen.getByRole('heading', { name: 'Audit log' })).toHaveFocus();
    });

    it('says when the log has no such entry', async () => {
      search.value = 'entry=7';
      answer(page([entry(3)]));
      render(<AdminAuditLogPage />);
      expect(await screen.findByText('The log has no entry with this number.')).toBeVisible();
    });

    it('says why it could not be read, and reads it again', async () => {
      search.value = 'entry=7';
      answer(new Error('Service unavailable'));
      render(<AdminAuditLogPage />);
      const drawer = within(screen.getByRole('dialog'));
      expect(await drawer.findByText('Service unavailable')).toBeVisible();
      answer(page([entry(7)]));
      fireEvent.click(drawer.getByRole('button', { name: 'Try again' }));
      expect(
        await screen.findByRole('dialog', { name: 'Paused new work on runner-b' }),
      ).toBeVisible();
    });
  });

  it('names a named admin token and its owner, and links to the owner', async () => {
    vi.mocked(lookupAccounts).mockResolvedValueOnce({
      accounts: [{ id: '01KQGM0E6VEG598F', email: 'ada@example.edu' } as AccountEntry],
    });
    list.mockResolvedValue(
      page([
        entry(2, {
          ...ON_GPU_NODE,
          actor_id: 'token:atk_01KQ',
          actor_type: 'named_token',
          actor_account_id: null,
          actor_label: 'ada',
          actor_token: { id: 'atk_01KQ', name: 'deploy-bot', owner_account_id: '01KQGM0E6VEG598F' },
        }),
      ]),
    );
    render(<AdminAuditLogPage />);
    const row = await screen.findByRole('button', { name: /Paused new work on gpu-node-a/ });
    const [item] = records();
    const [who] = within(item).getAllByRole('cell');
    expect(who).toHaveTextContent(/^deploy-bot · Admin token, owned by/);
    const owner = await within(who).findByRole('link', { name: 'ada@example.edu' });
    expect(owner).toHaveAttribute('href', '/admin/users/01KQGM0E6VEG598F');

    fireEvent.click(row);

    expect(fact('By')).toHaveTextContent(/^deploy-bot · Admin token, owned by/);
    expect(within(fact('By')).getByText('token:atk_01KQ')).toBeInTheDocument();
    expect(within(fact('By')).getByRole('link', { name: 'ada@example.edu' })).toBeVisible();
  });

  it("keeps a named token's recorded owner when the account cannot be read", async () => {
    list.mockResolvedValue(
      page([
        entry(2, {
          ...ON_GPU_NODE,
          actor_id: 'token:atk_01KQ',
          actor_type: 'named_token',
          actor_account_id: null,
          actor_label: 'ada',
          actor_deleted: true,
          actor_token: { id: 'atk_01KQ', name: 'deploy-bot', owner_account_id: '01KQGM0E6VEG598F' },
        }),
      ]),
    );
    render(<AdminAuditLogPage />);
    await screen.findByRole('button', { name: /Paused new work on gpu-node-a/ });
    const [who] = within(records()[0]).getAllByRole('cell');
    expect(within(who).getByText('deploy-bot')).toBeInTheDocument();
    expect(within(who).getByText('ada')).toBeInTheDocument();
    expect(within(who).getByText('…EG598F')).toBeInTheDocument();
  });

  it('warns that no person is attached to the shared recovery token', async () => {
    list.mockResolvedValue(
      page([
        entry(1, {
          ...ON_GPU_NODE,
          actor_id: 'admin-token',
          actor_type: 'break_glass',
          actor_account_id: null,
          actor_label: null,
        }),
      ]),
    );
    render(<AdminAuditLogPage />);
    const row = await screen.findByRole('button', { name: /Paused new work on gpu-node-a/ });
    const [who] = within(records()[0]).getAllByRole('cell');
    expect(within(who).getByText('Shared recovery token')).toBeInTheDocument();
    expect(within(who).getByText('No person attached')).toBeInTheDocument();

    fireEvent.click(row);

    expect(fact('By')).toHaveTextContent('No person attached');
    expect(fact('By')).toHaveTextContent('Anyone holding the deployment’s ADMIN_TOKEN could have');
  });

  describe('in New York', () => {
    inTimeZone('America/New_York');

    it("gives the time of a change in the viewer's zone, with UTC on hover and in its details", async () => {
      list.mockResolvedValue(page([entry(1, { created_at: '2025-10-07T13:00:00Z' })]));
      render(<AdminAuditLogPage />);
      const row = await screen.findByRole('button', { name: /Paused new work on runner-b/ });
      const hover = /^Oct 7, 2025, 9:00:00\sAM EDT\nOct 7, 2025, 1:00:00\sPM UTC$/;
      expect(screen.getByText('7 Oct 2025, 09:00')).toHaveAttribute(
        'title',
        expect.stringMatching(hover),
      );

      fireEvent.click(row);

      expect(screen.getByText(/^Oct 7, 2025, 9:00:00\sAM EDT$/)).toHaveAttribute(
        'title',
        expect.stringMatching(hover),
      );
      // UTC is text too, for those who cannot hover.
      expect(within(fact('When')).getByText(/^Oct 7, 2025, 1:00:00\sPM UTC$/)).not.toHaveAttribute(
        'title',
      );
    });
  });

  it('says when nothing is recorded, and retries a failed read', async () => {
    list.mockRejectedValueOnce(new Error('Service unavailable'));
    render(<AdminAuditLogPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Service unavailable');

    expect(screen.getByRole('alert')).toHaveTextContent('Could not load entries.');
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));

    expect(await screen.findByText('Nothing recorded here yet.')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  });

  it('never pages a new filter with the cursor of the old one', async () => {
    list.mockResolvedValueOnce(page([entry(5)], 5));
    list.mockRejectedValueOnce(new Error('Service unavailable'));
    render(<AdminAuditLogPage />);
    expect(await screen.findByRole('button', { name: 'Show more entries' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Data access' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Service unavailable');
    expect(screen.queryByRole('button', { name: 'Show more entries' })).not.toBeInTheDocument();
    expect(list).toHaveBeenCalledTimes(2);
  });

  it('shows people unless asked to include automation', async () => {
    list.mockResolvedValue(page([entry(1)]));
    render(<AdminAuditLogPage />);
    await screen.findByText('Paused new work on runner-b');

    openFilters();
    choose('Automation', 'Shown');

    await waitFor(() =>
      expect(list).toHaveBeenLastCalledWith({ ...FIRST, actors: 'all' }, expect.anything()),
    );
  });

  it("narrows to one account's history from the address, people first as everywhere", async () => {
    search.value = 'user=acct-7';
    list.mockResolvedValue(
      page([
        entry(1, {
          action: 'agent.local_account.approve',
          category: 'accounts',
          target_type: 'account',
          target_id: 'acct-7',
          target_user_id: 'acct-7',
          subject_label: 'alice@example.com',
          details: {},
        }),
      ]),
    );
    render(<AdminAuditLogPage />);

    expect(await screen.findByText('Approved alice@example.com (acct-7)')).toBeInTheDocument();
    expect(screen.getByText('Only about').nextElementSibling).toHaveTextContent(
      'alice@example.com (acct-7)',
    );
    expect(list).toHaveBeenCalledWith({ ...FIRST, user: 'acct-7' }, expect.anything());
    openFilters();
    choose('Automation', 'Shown');
    await waitFor(() =>
      expect(list).toHaveBeenLastCalledWith(
        { ...FIRST, actors: 'all', user: 'acct-7' },
        expect.anything(),
      ),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Remove the filter Only about' }));

    await waitFor(() =>
      expect(list).toHaveBeenLastCalledWith({ ...FIRST, actors: 'all' }, expect.anything()),
    );
  });

  it('names the account of a link once, when it knows it, and keeps the name', async () => {
    search.value = 'user=acct-7';
    const about = {
      action: 'agent.local_account.approve',
      target_type: 'account',
      target_id: 'acct-7',
      target_user_id: 'acct-7',
      subject_label: 'alice@example.com',
    };
    let answer = (_page: AdminAuditLogResponse) => {};
    list.mockImplementation(() => new Promise((resolve) => (answer = resolve)));
    render(<AdminAuditLogPage />);
    const chip = () => (screen.getByText('Only about').parentElement as HTMLElement).textContent;
    expect(chip()).toBe('Only about');
    await act(async () => answer(page([entry(1, about)])));
    expect(chip()).toBe('Only aboutalice@example.com (acct-7)');

    // Rows that are on their way, or none, do not take the name back.
    fireEvent.click(screen.getByRole('button', { name: 'Settings' }));
    expect(chip()).toBe('Only aboutalice@example.com (acct-7)');
    await act(async () => answer(page([])));
    expect(chip()).toBe('Only aboutalice@example.com (acct-7)');
  });

  it('has the ID of an account that the log could not be read for', async () => {
    search.value = 'user=01JF8Z6Q3V0R5K7N2M4P6T8W9Y';
    list.mockRejectedValue(new Error('Service unavailable'));
    render(<AdminAuditLogPage />);
    expect(await screen.findByText('…6T8W9Y')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Remove the filter Only about' })).toBeVisible();
  });

  it('narrows to one object from the address', async () => {
    search.value = 'target_type=sandbox&target_id=asbx_1';
    render(<AdminAuditLogPage />);
    expect(await screen.findByText('sandbox asbx_1')).toBeInTheDocument();
    expect(list).toHaveBeenCalledWith(
      { ...FIRST, target: { type: 'sandbox', id: 'asbx_1' } },
      expect.anything(),
    );
  });

  it("shows a request's final result beside it", async () => {
    // One clock read: two, a millisecond apart, put the result 119.999 s after the row.
    const requestedAt = Date.now() - 120_000;
    list.mockResolvedValue(
      page([
        entry(2, {
          action: 'agent.sandbox.delete.requested',
          outcome: 'requested',
          details: { sandbox_id: 'asbx_1' },
          result: 'failed',
          created_at: new Date(requestedAt).toISOString(),
          result_at: new Date(requestedAt + 120_000).toISOString(),
        }),
        entry(1, { action: 'agent.compute.server.add', outcome: 'requested', details: {} }),
      ]),
    );
    render(<AdminAuditLogPage />);
    expect(await screen.findByText(/Failed 2 min later/)).toBeInTheDocument();
    expect(screen.getByText(/Still in progress/)).toBeInTheDocument();
  });

  it('does not call a request stale whose operation was removed with its server', async () => {
    const old = {
      action: 'agent.compute.server.add',
      outcome: 'requested',
      details: {},
      created_at: new Date(Date.now() - 5 * 86_400_000).toISOString(),
    } as const;
    list.mockResolvedValue(page([entry(2, { ...old, result: 'unrecorded' }), entry(1, old)]));
    render(<AdminAuditLogPage />);
    const [lost, running] = (await screen.findAllByRole('rowheader')).map((what) =>
      what.closest('tr'),
    );
    expect(lost).toHaveTextContent('Outcome no longer recorded');
    expect(lost).not.toHaveTextContent(/Stale|in progress/);
    // One that is really still running, with no news for as long, stays stale.
    expect(running).toHaveTextContent('Stale: still in progress, no update for 5 d');
  });

  it('says when actions could not be recorded', async () => {
    list.mockResolvedValue(page([entry(1)], null, 2));
    render(<AdminAuditLogPage />);
    expect(
      await screen.findByText(/2 actions in the last 7 days could not be recorded/),
    ).toBeInTheDocument();
  });

  describe('the filters', () => {
    inTimeZone('America/New_York');

    const type = (field: HTMLElement, value: string) =>
      fireEvent.change(field, { target: { value } });

    it('apply who, what, text and days as they are given, in the address bar', async () => {
      render(<AdminAuditLogPage />);
      await screen.findByText('Nothing recorded here yet.');

      type(screen.getByRole('searchbox', { name: 'Search' }), ' lab member ');
      await waitFor(() => expect(window.location.search).toBe('?q=lab+member'));
      const panel = openFilters();
      type(panel.getByRole('searchbox', { name: 'By' }), 'juncheng');
      await waitFor(() => expect(window.location.search).toContain('actor=juncheng'));
      type(panel.getByRole('searchbox', { name: 'On' }), 'runner-b');
      await waitFor(() => expect(window.location.search).toContain('target=runner-b'));
      expect(panel.queryByLabelText('From')).not.toBeInTheDocument();
      choose('Period', 'Dates…');
      type(panel.getByLabelText('From'), '2026-12-01');
      type(panel.getByLabelText('To'), '2026-12-02');

      await waitFor(() =>
        expect(list).toHaveBeenLastCalledWith(
          {
            ...FIRST,
            q: 'lab member',
            actor: 'juncheng',
            targetText: 'runner-b',
            since: '2026-12-01T05:00:00.000Z',
            until: '2026-12-03T05:00:00.000Z',
          },
          expect.anything(),
        ),
      );
      expect(new URLSearchParams(window.location.search).toString()).toBe(
        'q=lab+member&actor=juncheng&target=runner-b&from=2026-12-01&to=2026-12-02',
      );
      expect(await screen.findByText('No entries match')).toBeVisible();
      expect(screen.getByRole('button', { name: 'Filter 3' })).toBeInTheDocument();
    });

    it('read a day once its year is typed, and not on the way to it', async () => {
      render(<AdminAuditLogPage />);
      await screen.findByText('Nothing recorded here yet.');
      const panel = openFilters();
      choose('Period', 'Dates…');
      const from = panel.getByLabelText('From');
      const asked = list.mock.calls.length;
      for (const year of ['0002', '0020', '0202']) type(from, `${year}-12-01`);
      expect(from).toHaveValue('0202-12-01');
      expect(window.location.search).toBe('');
      type(from, '2025-12-01');
      expect(window.location.search).toBe('?from=2025-12-01');
      await waitFor(() => expect(list).toHaveBeenCalledTimes(asked + 1));
      // A day left half typed is not what the log is held to.
      type(from, '0002-12-01');
      fireEvent.blur(from);
      expect(from).toHaveValue('2025-12-01');
      type(from, '');
      expect(window.location.search).toBe('');
    });

    it('come from the address, and hold for the pages after the first', async () => {
      search.value =
        'category=servers&action=agent.runner_host.drain&actor=admin%3Au-me&actors=all&from=2026-12-01';
      list.mockResolvedValueOnce(page([entry(5)], 5));
      list.mockResolvedValueOnce(page([entry(4)]));
      render(<AdminAuditLogPage />);
      await screen.findByText('Paused new work on runner-b');

      expect(screen.getByRole('button', { name: 'Servers' })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
      const removals = screen.getAllByRole('button', { name: /^Remove the filter/ });
      expect(removals.map((button) => button.parentElement?.textContent)).toEqual([
        'ActionRunner host drain',
        'Byadmin:u-me',
        expect.stringMatching(/^PeriodFrom 1 Dec/),
        'AutomationShown',
      ]);
      const panel = openFilters();
      expect(panel.getByRole('searchbox', { name: 'By' })).toHaveValue('admin:u-me');
      expect(panel.getByLabelText('From')).toHaveValue('2026-12-01');
      expect(panel.getByRole('combobox', { name: /Automation/ })).toHaveTextContent('Shown');
      const filtered = {
        ...FIRST,
        category: 'servers',
        actors: 'all',
        action: 'agent.runner_host.drain',
        actor: 'admin:u-me',
        since: '2026-12-01T05:00:00.000Z',
      };
      expect(list).toHaveBeenCalledWith(filtered, expect.anything());

      fireEvent.click(screen.getByRole('button', { name: 'Show more entries' }));

      await waitFor(() =>
        expect(list).toHaveBeenLastCalledWith({ ...filtered, before: 5 }, expect.anything()),
      );
    });

    it('drop an action that is not in the kind of change chosen, and all clear at once', async () => {
      search.value = 'action=agent.runner_host.drain&q=runner';
      render(<AdminAuditLogPage />);
      await screen.findByText('No entries match');

      fireEvent.click(screen.getByRole('button', { name: 'Accounts' }));

      await waitFor(() =>
        expect(list).toHaveBeenLastCalledWith(
          { ...FIRST, category: 'accounts', q: 'runner' },
          expect.anything(),
        ),
      );

      clearFilters();

      await waitFor(() => expect(list).toHaveBeenLastCalledWith(FIRST, expect.anything()));
      expect(screen.getByRole('searchbox', { name: 'Search' })).toHaveValue('');
      expect(window.location.search).toBe('');
    });

    it('clear all but the account that a link opened, which its cross ends and Back returns to', async () => {
      search.value = 'user=acct-7&actors=all&q=runner';
      window.history.replaceState(null, '', `/admin/audit?${search.value}`);
      render(<AdminAuditLogPage />);
      await screen.findByText('No entries match');
      fireEvent.click(screen.getAllByRole('button', { name: 'Clear filters' })[0]);
      const linked = { ...FIRST, user: 'acct-7', actors: 'all' };
      await waitFor(() => expect(list).toHaveBeenLastCalledWith(linked, expect.anything()));
      expect(window.location.search).toBe('?user=acct-7&actors=all');
      expect(screen.getByText('Only about')).toBeVisible();
      expect(screen.queryByRole('button', { name: 'Clear filters' })).not.toBeInTheDocument();

      fireEvent.click(screen.getByRole('button', { name: 'Remove the filter Only about' }));
      const all = { ...FIRST, actors: 'all' };
      await waitFor(() => expect(list).toHaveBeenLastCalledWith(all, expect.anything()));
      expect(window.location.search).toBe('?actors=all');
      expect(screen.queryByText('Only about')).not.toBeInTheDocument();

      window.history.back();
      expect(await screen.findByText('Only about')).toBeVisible();
      expect(window.location.search).toBe('?user=acct-7&actors=all');
      expect(screen.getByRole('button', { name: 'Remove the filter Automation' })).toBeVisible();
    });

    it('read a day range given backwards forwards', async () => {
      search.value = 'from=2026-12-20&to=2026-12-01';
      render(<AdminAuditLogPage />);
      await screen.findByText('No entries match');
      const range = { since: '2026-12-01T05:00:00.000Z', until: '2026-12-21T05:00:00.000Z' };
      expect(list).toHaveBeenLastCalledWith({ ...FIRST, ...range }, expect.anything());
      expect(screen.getByText('Period').nextElementSibling).toHaveTextContent(/^1 Dec.* to 20 Dec/);

      type(screen.getByRole('searchbox', { name: 'Search' }), 'runner');

      await waitFor(() =>
        expect(list).toHaveBeenLastCalledWith(
          { ...FIRST, ...range, q: 'runner' },
          expect.anything(),
        ),
      );
      expect(new URLSearchParams(window.location.search).toString()).toBe(
        'q=runner&from=2026-12-20&to=2026-12-01',
      );
    });

    it('hold the log to the last days up to now', async () => {
      render(<AdminAuditLogPage />);
      await screen.findByText('Nothing recorded here yet.');
      openFilters();
      choose('Period', 'Last 7 days');
      await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
      const { since, until } = list.mock.calls[1][0]!;
      const week = 7 * 86_400_000;
      expect(Math.abs(Date.now() - Date.parse(since!) - week)).toBeLessThan(60_000);
      expect(until).toBeNull();
      expect(window.location.search).toBe('?period=7d');
    });

    it('have the kinds of change that are not in the bar', async () => {
      search.value = 'category=settings';
      render(<AdminAuditLogPage />);
      await screen.findByText('No entries match');
      openFilters();
      choose('Kind', 'Measurements');
      await waitFor(() =>
        expect(list).toHaveBeenLastCalledWith(
          { ...FIRST, category: 'measurements' },
          expect.anything(),
        ),
      );
      expect(screen.getByRole('button', { name: 'All' })).toHaveAttribute('aria-pressed', 'true');
      fireEvent.click(screen.getByRole('button', { name: 'Remove the filter Kind' }));
      await waitFor(() => expect(list).toHaveBeenLastCalledWith(FIRST, expect.anything()));
    });

    it.each([
      ['one account', 'user=acct-7', { user: 'acct-7' }],
      [
        'one object',
        'target_type=sandbox&target_id=asbx_1',
        { target: { type: 'sandbox', id: 'asbx_1' } },
      ],
    ])('come off one at a time, and leave the history of %s', async (_, query, scope) => {
      search.value = `${query}&action=agent.sandbox.stop`;
      render(<AdminAuditLogPage />);
      await screen.findByText('No entries match');

      fireEvent.click(screen.getByRole('button', { name: 'Remove the filter Action' }));

      await waitFor(() =>
        expect(list).toHaveBeenLastCalledWith({ ...FIRST, ...scope }, expect.anything()),
      );
      expect(new URLSearchParams(window.location.search).toString()).toBe(query);
      expect(screen.getByText('Only about')).toBeVisible();
    });
  });

  it('reads again with Refresh, and says over the rows when that failed', async () => {
    list.mockResolvedValueOnce(page([entry(1)]));
    list.mockRejectedValueOnce(new Error('Service unavailable'));
    render(<AdminAuditLogPage />);
    await screen.findByText('Paused new work on runner-b');
    const refresh = screen.getByRole('button', { name: 'Refresh' });
    await waitFor(() => expect(refresh).toHaveAttribute('aria-disabled', 'false'));
    fireEvent.click(refresh);
    const notice = await screen.findByText(/^Could not refresh\. Showing \d\d:\d\d\.$/);
    expect(notice.closest('[role="status"]')).toHaveTextContent('Service unavailable');
    expect(screen.getByText('Paused new work on runner-b')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(screen.queryByText(/^Could not refresh/)).not.toBeInTheDocument());
  });

  it('marks a request with no news for six hours as stale', async () => {
    const hours = (n: number) => new Date(Date.now() - n * 3_600_000).toISOString();
    list.mockResolvedValue(
      page([
        entry(3, {
          action: 'agent.compute.server.add',
          outcome: 'requested',
          details: {},
          created_at: hours(22),
          progress_at: hours(21),
        }),
        entry(2, {
          action: 'agent.compute.server.add',
          outcome: 'requested',
          details: {},
          created_at: hours(22),
          progress_at: hours(1),
        }),
        entry(1, {
          action: 'agent.sandbox.delete.requested',
          outcome: 'requested',
          details: { sandbox_id: 'asbx_1' },
          created_at: hours(8),
        }),
      ]),
    );
    render(<AdminAuditLogPage />);
    const rows = (await screen.findAllByRole('row')).slice(1);

    expect(rows[0]).toHaveTextContent('Stale: still in progress, no update for 21 h');
    expect(within(rows[0]).getByText('Stale')).toHaveAttribute(
      'title',
      'No update in more than 6 hours',
    );
    expect(within(rows[0]).getByText('21 h').tagName).toBe('TIME');
    expect(rows[1]).toHaveTextContent('Still in progress');
    expect(rows[1]).not.toHaveTextContent('Stale');
    expect(rows[2]).toHaveTextContent('Stale: still in progress, no update for 8 h');
    fireEvent.click(within(rows[0]).getByRole('button', { name: 'Requested a new server' }));
    expect(fact('Result')).toHaveTextContent('Stale: still in progress, no update for 21 h');
  });

  describe('a change', () => {
    const change = (details: Record<string, unknown>) =>
      page([entry(1, { action: 'agent.host_settings.set', category: 'settings', details })]);

    it('of one value has it before and after among the facts', async () => {
      list.mockResolvedValue(
        change({
          changes: { agent_timeout_s: 7200, terminal_limit: 4 },
          old_values: { agent_timeout_s: 3600, terminal_limit: 4 },
        }),
      );
      render(<AdminAuditLogPage />);
      await openRow(/^Changed Longest turn/);

      expect(fact('Changed')).toHaveTextContent('Longest turn');
      expect(fact('Before')).toHaveTextContent('1 h');
      expect(fact('After')).toHaveTextContent('2 h');
      const raw = screen.getByText(/"agent_timeout_s": 7200/);
      expect(raw).not.toBeVisible();

      fireEvent.click(screen.getByText('As recorded'));

      expect(raw).toBeVisible();
    });

    it('of an application setting says its name and unit', async () => {
      list.mockResolvedValue(
        page([
          entry(1, {
            action: 'agent.settings.update',
            category: 'settings',
            details: {
              changes: { 'accounts.session_ttl_days': 1 },
              old_values: { 'accounts.session_ttl_days': 30 },
            },
          }),
        ]),
      );
      render(<AdminAuditLogPage />);
      await openRow(/^Changed Sign in again after/);

      expect(fact('Before')).toHaveTextContent('30 days');
      expect(fact('After')).toHaveTextContent('1 day');
    });

    it('of several has a line for each', async () => {
      list.mockResolvedValue(
        change({
          changes: {
            agent_timeout_s: { previous: 3600, value: 7200 },
            terminal_limit: { previous: null, value: 4 },
          },
        }),
      );
      render(<AdminAuditLogPage />);
      await openRow(/^Changed 2 settings/);
      expect(
        within(records()[0]).getByText('Longest turn: 1 h → 2 h, terminal limit: Default → 4'),
      ).toBeInTheDocument();

      const table = within(screen.getByRole('table', { name: 'Changes' }));
      expect(
        table.getAllByRole('row').map((row) => [...row.children].map((c) => c.textContent)),
      ).toEqual([
        ['Changed', 'Before', 'After'],
        ['Longest turn', '1 h', '2 h'],
        ['terminal limit', 'Default', '4'],
      ]);
    });
  });

  it('links to everything one actor did, automation included when it is automation', async () => {
    list.mockResolvedValue(
      page([
        entry(2),
        entry(1, {
          action: 'agent.sandbox.delete.requested',
          actor_id: 'sandbox-deletion-worker',
          actor_type: 'system',
          actor_account_id: null,
          details: { sandbox_id: 'asbx_1' },
        }),
      ]),
    );
    render(<AdminAuditLogPage />);
    await openRow(/^Paused new work/);
    expect(screen.getByRole('link', { name: 'Show only this actor' })).toHaveAttribute(
      'href',
      '/admin/audit?actor=admin%3Au-me',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));

    await openRow(/asbx_1/);
    expect(screen.getByRole('link', { name: 'Show only this actor' })).toHaveAttribute(
      'href',
      '/admin/audit?actors=all&actor=sandbox-deletion-worker',
    );
  });

  describe('export', () => {
    it('writes every row the filters match and says how many', async () => {
      search.value = 'category=servers';
      list.mockResolvedValueOnce(page([entry(3)], 3));
      list.mockResolvedValueOnce(page([entry(3), entry(2)], 2));
      list.mockResolvedValueOnce(page([entry(1, { reason: '=HYPERLINK("x")' })]));
      render(<AdminAuditLogPage />);
      await screen.findByText('Paused new work on runner-b');
      fireEvent.click(screen.getByRole('button', { name: 'Export' }));
      expect(screen.getByRole('menu', { name: 'Export' })).toHaveAccessibleDescription(
        'The rows these filters match, newest first, up to 5,000.',
      );
      fireEvent.click(screen.getByRole('menuitem', { name: 'Export CSV' }));

      expect(await screen.findByText(/Exported 3 rows to audit-log-.*\.csv\./)).toBeVisible();
      const query = { ...FIRST, category: 'servers', before: null, limit: 100 };
      expect(list).toHaveBeenNthCalledWith(2, query, expect.anything());
      expect(list).toHaveBeenNthCalledWith(3, { ...query, before: 2 }, expect.anything());
      const [blob, filename] = save.mock.calls[0];
      expect(filename).toMatch(/^audit-log-\d{4}-\d{2}-\d{2}T\d{4}Z\.csv$/);
      const text = await blob.text();
      expect(text.split('\r\n')[1]).toMatch(/^3,.*,agent\.runner_host\.drain,Paused new work/);
      // A spreadsheet must not run a reason as a formula.
      expect(text).toContain('"\'=HYPERLINK(""x"")"');
    });

    it('says when the limit cut the export short', async () => {
      let id = 10_000;
      list.mockImplementation(async (query) => {
        if (!query?.limit) return page([entry(1)]);
        const rows = Array.from({ length: 100 }, () => entry((id -= 1)));
        return page(rows, id);
      });
      render(<AdminAuditLogPage />);
      await screen.findByText('Paused new work on runner-b');

      fireEvent.click(screen.getByRole('button', { name: 'Export' }));
      fireEvent.click(screen.getByRole('menuitem', { name: 'Export JSON' }));

      expect(
        await screen.findByText(/Exported the newest 5,000 rows to audit-log-.*\.json\. More rows/),
      ).toBeVisible();
      const body = JSON.parse(await save.mock.calls[0][0].text());
      expect(body).toMatchObject({ limit: 5000, truncated: true, count: 5000 });
      expect(body.entries[0].description).toBe('Paused new work on runner-b');
    });

    it('is given up for good when other rows are asked for', async () => {
      let signal: AbortSignal | undefined;
      list.mockImplementation(async (query, asked) => {
        if (!query?.limit) return page([entry(1)]);
        signal = asked;
        return new Promise(() => undefined);
      });
      render(<AdminAuditLogPage />);
      await screen.findByText('Paused new work on runner-b');
      const button = screen.getByRole('button', { name: 'Export' });
      fireEvent.click(button);
      fireEvent.click(screen.getByRole('menuitem', { name: 'Export CSV' }));
      expect(screen.getByText(/Reading rows/)).toBeVisible();
      expect(signal?.aborted).toBe(false);
      fireEvent.click(screen.getByRole('button', { name: 'Settings' }));
      expect(signal?.aborted).toBe(true);
      expect(screen.queryByText(/Reading rows/)).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'All' }));
      expect(screen.queryByText(/Reading rows/)).not.toBeInTheDocument();
      expect(button).toHaveAttribute('aria-disabled', 'false');
    });

    it('can be stopped while it reads', async () => {
      let signal: AbortSignal | undefined;
      list.mockImplementation(async (query, asked) => {
        if (!query?.limit) return page([entry(1)]);
        signal = asked;
        return new Promise(() => undefined);
      });
      render(<AdminAuditLogPage />);
      await screen.findByText('Paused new work on runner-b');
      const button = screen.getByRole('button', { name: 'Export' });
      fireEvent.click(button);
      fireEvent.click(screen.getByRole('menuitem', { name: 'Export CSV' }));
      expect(screen.getByText(/Reading rows… 0 so far\./)).toBeVisible();
      expect(button).toHaveAttribute('aria-disabled', 'true');

      fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

      expect(signal?.aborted).toBe(true);
      expect(screen.queryByText(/Reading rows/)).not.toBeInTheDocument();
      expect(button).toHaveAttribute('aria-disabled', 'false');
      expect(save).not.toHaveBeenCalled();
    });
  });
});
