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

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AccountEntry } from '@/lib/api/accounts';
import { lookupAccounts } from '@/lib/api/accountLookup';
import type { AdminAuditLogEntry, AdminAuditLogResponse } from '@/lib/api/admin';
import { inTimeZone } from '@/test/timeZone';

const address = vi.hoisted(() => ({ query: '' }));
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(address.query),
}));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'u-me' } } }),
}));
vi.mock('@/lib/api/admin', () => ({
  listAdminAuditLog: vi.fn(),
  getAgentRunnerHosts: vi.fn(),
}));
vi.mock('@/lib/saveFile', () => ({ saveFile: vi.fn() }));

import { getAgentRunnerHosts, listAdminAuditLog } from '@/lib/api/admin';
import { saveFile } from '@/lib/saveFile';

import { openAbout } from '../aboutTestFixtures';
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
    target_id: 'rtx6000b',
    target_label: null,
    details: { host: 'rtx6000b' },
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
  action: null,
  actor: null,
  targetText: null,
  q: null,
  since: null,
  until: null,
  before: null,
};

beforeEach(() => {
  address.query = '';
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
        label: 'Turn time limit',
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
});

const records = () => screen.getAllByRole('rowgroup').slice(1);

describe('admin Audit log', () => {
  it('shows each change as who, what and when', async () => {
    list.mockResolvedValue(
      page([
        entry(3, {
          action: 'agent.host_settings.set',
          category: 'settings',
          details: { changes: { agent_timeout_s: { previous: 3600, value: 7200 } } },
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
      await screen.findByText('Set Turn time limit to 2 h for all servers (was 1 h)'),
    ).toBeInTheDocument();
    expect(screen.getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual([
      'By',
      'What',
      'Result',
      'When',
    ]);
    const rows = records();
    expect(within(rows[0]).getByText('You')).toBeInTheDocument();
    expect(within(rows[0]).getByText('Done')).toBeInTheDocument();
    expect(within(rows[0]).getByText('2m ago')).toBeInTheDocument();
    // The end of the id tells apart accounts made together.
    expect(within(rows[1]).getByText('juncheng')).toBeInTheDocument();
    expect(within(rows[1]).getByText('…EG598F')).toBeInTheDocument();
    expect(within(rows[1]).getByText('Paused new work on rtx6000b')).toBeInTheDocument();
    expect(within(rows[2]).getByText('Failed')).toBeInTheDocument();
    expect(list).toHaveBeenCalledWith(FIRST, expect.anything());
  });

  it('asks for one kind of change at a time', async () => {
    list.mockResolvedValueOnce(page([entry(2)]));
    list.mockResolvedValueOnce(
      page([entry(9, { action: 'agent.database.query', details: { table: 'agent_jobs' } })]),
    );
    render(<AdminAuditLogPage />);
    await screen.findByText('Paused new work on rtx6000b');

    fireEvent.click(screen.getByRole('button', { name: 'Data access' }));

    expect(await screen.findByText('Queried database table agent_jobs')).toBeInTheDocument();
    expect(screen.queryByText('Paused new work on rtx6000b')).not.toBeInTheDocument();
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
    await screen.findByText('Paused new work on rtx6000b');

    fireEvent.click(screen.getByRole('button', { name: 'Show more entries' }));

    expect(await screen.findByText('Resumed new work on rtx6000b')).toBeInTheDocument();
    expect(screen.getByText('Paused new work on rtx6000b')).toBeInTheDocument();
    expect(list).toHaveBeenLastCalledWith({ ...FIRST, before: 5 }, expect.anything());
    expect(screen.queryByRole('button', { name: 'Show more entries' })).not.toBeInTheDocument();
  });

  it('reads the page that failed again on Retry, and keeps the older changes already read', async () => {
    list.mockResolvedValueOnce(page([entry(5)], 5));
    list.mockResolvedValueOnce(page([entry(4, { action: 'agent.runner_host.undrain' })], 4));
    list.mockRejectedValueOnce(new Error('Service unavailable'));
    render(<AdminAuditLogPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Show more entries' }));
    await screen.findByText('Resumed new work on rtx6000b');
    fireEvent.click(screen.getByRole('button', { name: 'Show more entries' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Service unavailable');

    list.mockResolvedValueOnce(page([entry(3)]));
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.getAllByText('Paused new work on rtx6000b')).toHaveLength(2));
    expect(list).toHaveBeenLastCalledWith({ ...FIRST, before: 4 }, expect.anything());
    expect(screen.getByText('Resumed new work on rtx6000b')).toBeInTheDocument();
  });

  it('opens the recorded action, address and details under a row', async () => {
    list.mockResolvedValue(
      page([entry(1, { target_user_id: 'user-7', subject_label: 'alice@example.com' })]),
    );
    render(<AdminAuditLogPage />);
    const row = await screen.findByRole('button', { name: /Paused new work on rtx6000b/ });
    expect(screen.queryByText('203.0.113.9')).not.toBeInTheDocument();

    fireEvent.click(row);

    expect(row).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('agent.runner_host.drain')).toBeInTheDocument();
    expect(screen.getByText('203.0.113.9')).toBeInTheDocument();
    expect(screen.getByText('user-7')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Show only this account' })).toHaveAttribute(
      'href',
      '/admin/audit?user=user-7',
    );
    expect(screen.getByRole('link', { name: 'Show only this' })).toHaveAttribute(
      'href',
      '/admin/audit?target_type=host&target_id=rtx6000b',
    );
    expect(screen.getByText(/"host": "rtx6000b"/)).toBeInTheDocument();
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
    expect(item).toHaveTextContent(/^Admin token · deploy-bot · owned by/);
    const owner = await within(item).findByRole('link', { name: 'ada@example.edu' });
    expect(owner).toHaveAttribute('href', '/admin/users/01KQGM0E6VEG598F');

    fireEvent.click(row);

    expect(screen.getByText('token:atk_01KQ')).toBeInTheDocument();
    expect(item).toHaveTextContent(/Admin token · deploy-bot · owned by/);
    expect(within(item).getAllByRole('link', { name: 'ada@example.edu' })).toHaveLength(2);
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
    const [item] = records();
    expect(within(item).getByText('deploy-bot')).toBeInTheDocument();
    expect(within(item).getByText('ada')).toBeInTheDocument();
    expect(within(item).getByText('…EG598F')).toBeInTheDocument();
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
    const [item] = records();
    expect(within(item).getByText('Shared recovery token')).toBeInTheDocument();
    expect(within(item).getByText('No person attached')).toBeInTheDocument();

    fireEvent.click(row);

    expect(
      screen.getByText(/No person is attached: anyone holding the deployment’s ADMIN_TOKEN/),
    ).toBeInTheDocument();
  });

  describe('in New York', () => {
    inTimeZone('America/New_York');

    it("gives the time of a change in the viewer's zone, with UTC on hover and in its details", async () => {
      list.mockResolvedValue(page([entry(1, { created_at: '2026-10-07T13:00:00Z' })]));
      render(<AdminAuditLogPage />);
      const row = await screen.findByRole('button', { name: /Paused new work on rtx6000b/ });
      const hover = /^Oct 7, 2026, 9:00:00\sAM EDT\nOct 7, 2026, 1:00:00\sPM UTC$/;
      expect(screen.getByText('Oct 7')).toHaveAttribute('title', expect.stringMatching(hover));

      fireEvent.click(row);

      expect(screen.getByText(/^Oct 7, 2026, 9:00:00\sAM EDT$/)).toHaveAttribute(
        'title',
        expect.stringMatching(hover),
      );
      // UTC is text too, for those who cannot hover.
      const when = screen.getByText('When', { selector: 'dt' }).nextElementSibling as HTMLElement;
      expect(within(when).getByText(/^Oct 7, 2026, 1:00:00\sPM UTC$/)).not.toHaveAttribute('title');
    });
  });

  it('says when nothing is recorded, and retries a failed read', async () => {
    list.mockRejectedValueOnce(new Error('Service unavailable'));
    render(<AdminAuditLogPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Service unavailable');

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));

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
    await screen.findByText('Paused new work on rtx6000b');

    fireEvent.click(screen.getByRole('checkbox', { name: /Include automation/ }));

    await waitFor(() =>
      expect(list).toHaveBeenLastCalledWith({ ...FIRST, actors: 'all' }, expect.anything()),
    );
  });

  it("narrows to one account's history from the address, people first as everywhere", async () => {
    address.query = 'user=acct-7';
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
    expect(screen.getByText('alice@example.com (acct-7)')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Show everything' })).toHaveAttribute(
      'href',
      '/admin/audit',
    );
    const automation = screen.getByRole('checkbox', { name: /Include automation/ });
    expect(automation).not.toBeChecked();
    expect(list).toHaveBeenCalledWith({ ...FIRST, user: 'acct-7' }, expect.anything());

    fireEvent.click(automation);

    await waitFor(() =>
      expect(list).toHaveBeenLastCalledWith(
        { ...FIRST, actors: 'all', user: 'acct-7' },
        expect.anything(),
      ),
    );
  });

  it('narrows to one object from the address', async () => {
    address.query = 'target_type=sandbox&target_id=asbx_1';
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
    const [lost, running] = (await screen.findAllByRole('rowheader')).map((by) => by.closest('tr'));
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

  describe('filters', () => {
    inTimeZone('America/New_York');

    it('applies who, what, an action, text and days together, in the address bar', async () => {
      render(<AdminAuditLogPage />);
      await screen.findByText('Nothing recorded here yet.');

      fireEvent.change(screen.getByRole('searchbox', { name: 'Search' }), {
        target: { value: ' lab member ' },
      });
      fireEvent.change(screen.getByRole('textbox', { name: 'By' }), {
        target: { value: 'juncheng' },
      });
      fireEvent.change(screen.getByRole('textbox', { name: 'Acted on' }), {
        target: { value: 'rtx6000b' },
      });
      fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-12-01' } });
      fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-12-02' } });
      expect(list).toHaveBeenCalledTimes(1);

      fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));

      await waitFor(() =>
        expect(list).toHaveBeenLastCalledWith(
          {
            ...FIRST,
            q: 'lab member',
            actor: 'juncheng',
            targetText: 'rtx6000b',
            since: '2026-12-01T05:00:00.000Z',
            until: '2026-12-03T05:00:00.000Z',
          },
          expect.anything(),
        ),
      );
      expect(new URLSearchParams(window.location.search).toString()).toBe(
        'q=lab+member&actor=juncheng&target=rtx6000b&from=2026-12-01&to=2026-12-02',
      );
      expect(await screen.findByText('Nothing recorded matches these filters.')).toBeVisible();
    });

    it('reads its filters from the address, and pages with the same ones', async () => {
      address.query =
        'category=servers&action=agent.runner_host.drain&actor=admin%3Au-me&actors=all&from=2026-12-01';
      list.mockResolvedValueOnce(page([entry(5)], 5));
      list.mockResolvedValueOnce(page([entry(4)]));
      render(<AdminAuditLogPage />);
      await screen.findByText('Paused new work on rtx6000b');

      expect(screen.getByRole('textbox', { name: 'By' })).toHaveValue('admin:u-me');
      expect(screen.getByLabelText('From')).toHaveValue('2026-12-01');
      expect(screen.getByRole('checkbox', { name: /Include automation/ })).toBeChecked();
      expect(screen.getByRole('button', { name: 'Servers' })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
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

    it('drops an action that is not in the kind of change chosen, and clears', async () => {
      address.query = 'action=agent.runner_host.drain&q=rtx';
      render(<AdminAuditLogPage />);
      await screen.findByText('Nothing recorded matches these filters.');

      fireEvent.click(screen.getByRole('button', { name: 'Accounts' }));

      await waitFor(() =>
        expect(list).toHaveBeenLastCalledWith(
          { ...FIRST, category: 'accounts', q: 'rtx' },
          expect.anything(),
        ),
      );

      fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));

      await waitFor(() => expect(list).toHaveBeenLastCalledWith(FIRST, expect.anything()));
      expect(screen.getByRole('searchbox', { name: 'Search' })).toHaveValue('');
      expect(window.location.search).toBe('');
    });

    it('reads a day range given backwards forwards, and still applies the form', async () => {
      address.query = 'from=2026-12-20&to=2026-12-01';
      render(<AdminAuditLogPage />);
      await screen.findByText('Nothing recorded matches these filters.');
      const range = { since: '2026-12-01T05:00:00.000Z', until: '2026-12-21T05:00:00.000Z' };
      expect(list).toHaveBeenLastCalledWith({ ...FIRST, ...range }, expect.anything());

      // The browser's own form checks must not refuse the backwards range.
      fireEvent.change(screen.getByRole('searchbox', { name: 'Search' }), {
        target: { value: 'rtx' },
      });
      fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));

      await waitFor(() =>
        expect(list).toHaveBeenLastCalledWith({ ...FIRST, ...range, q: 'rtx' }, expect.anything()),
      );
      expect(new URLSearchParams(window.location.search).toString()).toBe(
        'q=rtx&from=2026-12-20&to=2026-12-01',
      );
    });

    it("clears the form and keeps one account's history", async () => {
      address.query = 'user=acct-7';
      render(<AdminAuditLogPage />);
      await screen.findByText('Nothing recorded matches these filters.');
      expect(screen.queryByRole('button', { name: 'Clear filters' })).not.toBeInTheDocument();

      fireEvent.change(screen.getByRole('searchbox', { name: 'Search' }), {
        target: { value: 'rtx' },
      });
      fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
      await waitFor(() =>
        expect(list).toHaveBeenLastCalledWith(
          { ...FIRST, user: 'acct-7', q: 'rtx' },
          expect.anything(),
        ),
      );

      fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));

      await waitFor(() =>
        expect(list).toHaveBeenLastCalledWith({ ...FIRST, user: 'acct-7' }, expect.anything()),
      );
      expect(screen.getByRole('searchbox', { name: 'Search' })).toHaveValue('');
      expect(window.location.search).toBe('?user=acct-7');
      expect(screen.getByRole('link', { name: 'Show everything' })).toBeVisible();
      expect(screen.queryByRole('button', { name: 'Clear filters' })).not.toBeInTheDocument();
    });

    it('clears the form and keeps one object', async () => {
      address.query = 'target_type=sandbox&target_id=asbx_1&category=sandboxes';
      render(<AdminAuditLogPage />);
      await screen.findByText('Nothing recorded matches these filters.');

      fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));

      const object = { ...FIRST, target: { type: 'sandbox', id: 'asbx_1' } };
      await waitFor(() => expect(list).toHaveBeenLastCalledWith(object, expect.anything()));
      expect(new URLSearchParams(window.location.search).toString()).toBe(
        'target_type=sandbox&target_id=asbx_1',
      );
    });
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
    const rows = (await screen.findAllByRole('rowgroup')).slice(1);

    expect(rows[0]).toHaveTextContent('Stale: still in progress, no update for 21 h');
    expect(within(rows[0]).getByText('Stale')).toHaveAttribute(
      'title',
      'No update in more than 6 hours',
    );
    expect(within(rows[0]).getByText('21 h').tagName).toBe('TIME');
    expect(rows[1]).toHaveTextContent('Still in progress');
    expect(rows[1]).not.toHaveTextContent('Stale');
    expect(rows[2]).toHaveTextContent('Stale: still in progress, no update for 8 h');
  });

  it('shows a change as its fields before and after, with the raw JSON a click away', async () => {
    list.mockResolvedValue(
      page([
        entry(1, {
          action: 'agent.host_settings.set',
          category: 'settings',
          details: {
            changes: { agent_timeout_s: 7200, terminal_limit: 4 },
            old_values: { agent_timeout_s: 3600, terminal_limit: 4 },
          },
        }),
      ]),
    );
    render(<AdminAuditLogPage />);
    fireEvent.click(await screen.findByRole('button', { name: /Set Turn time limit/ }));

    const table = within(records()[0]).getByRole('table');
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((cell) => cell.textContent),
    ).toEqual(['Field', 'Before', 'After']);
    expect(within(table).getAllByRole('row')).toHaveLength(2);
    const changed = within(table).getByRole('row', { name: /Turn time limit/ });
    expect(within(changed).getByText('1 h')).toBeVisible();
    expect(within(changed).getByText('2 h')).toBeVisible();
    const raw = screen.getByText(/"agent_timeout_s": 7200/);
    expect(raw).not.toBeVisible();

    fireEvent.click(screen.getByText('Raw JSON'));

    expect(raw).toBeVisible();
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
    const rows = (await screen.findAllByRole('rowgroup')).slice(1);

    fireEvent.click(within(rows[0]).getByRole('button', { name: /^Paused new work/ }));
    expect(within(rows[0]).getByRole('link', { name: 'Show only this actor' })).toHaveAttribute(
      'href',
      '/admin/audit?actor=admin%3Au-me',
    );

    fireEvent.click(within(rows[1]).getByRole('button', { name: /asbx_1/ }));
    expect(within(rows[1]).getByRole('link', { name: 'Show only this actor' })).toHaveAttribute(
      'href',
      '/admin/audit?actors=all&actor=sandbox-deletion-worker',
    );
  });

  describe('export', () => {
    it('writes every row the filters match and says how many', async () => {
      address.query = 'category=servers';
      list.mockResolvedValueOnce(page([entry(3)], 3));
      list.mockResolvedValueOnce(page([entry(3), entry(2)], 2));
      list.mockResolvedValueOnce(page([entry(1, { reason: '=HYPERLINK("x")' })]));
      render(<AdminAuditLogPage />);
      await screen.findByText('Paused new work on rtx6000b');
      expect(openAbout('export')).toHaveTextContent('newest first, up to 5,000.');

      fireEvent.click(screen.getByRole('button', { name: 'Export CSV' }));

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
      await screen.findByText('Paused new work on rtx6000b');

      fireEvent.click(screen.getByRole('button', { name: 'Export JSON' }));

      expect(
        await screen.findByText(/Exported the newest 5,000 rows to audit-log-.*\.json\. More rows/),
      ).toBeVisible();
      const body = JSON.parse(await save.mock.calls[0][0].text());
      expect(body).toMatchObject({ limit: 5000, truncated: true, count: 5000 });
      expect(body.entries[0].description).toBe('Paused new work on rtx6000b');
    });
  });
});
