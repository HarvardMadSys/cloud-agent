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

import type { AdminAuditLogEntry, AgentRunnerHostPool } from '@/lib/api/admin';
import type {
  AdminOverview,
  AdminOverviewTopUsers,
  AdminSecurityChecks,
} from '@/lib/api/adminOverview';
import type { AdminUsageAggregate } from '@/lib/api/adminUsage';
import type { ComputeAllocation, ComputeServerSnapshot } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';

vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'u-me' } } }),
}));
const account = vi.hoisted(() => ({ signedIn: undefined as string | undefined }));
vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => account.signedIn,
}));
vi.mock('@/lib/api/adminOverview', () => ({
  getAdminOverview: vi.fn(),
  getAdminOverviewTopUsers: vi.fn(),
  getSecurityChecks: vi.fn(),
}));
vi.mock('@/lib/api/compute', () => ({ getComputeServers: vi.fn() }));
vi.mock('@/lib/api/admin', () => ({ getAgentRunnerHosts: vi.fn() }));

import { lookupAccounts } from '@/lib/api/accountLookup';
import type { AccountEntry } from '@/lib/api/accounts';
import { getAgentRunnerHosts } from '@/lib/api/admin';
import {
  getAdminOverview,
  getAdminOverviewTopUsers,
  getSecurityChecks,
} from '@/lib/api/adminOverview';
import { getComputeServers } from '@/lib/api/compute';
import { allocationFields, hostFields, nodeAddress } from '@/test/compute';

import AdminOverviewPage from './page';

const NOW = Date.UTC(2026, 11, 21, 12);
const iso = (time: number) => new Date(time).toISOString();
const HOUR = 3_600_000;

function sensitive(id: number, over: Partial<AdminAuditLogEntry> = {}): AdminAuditLogEntry {
  return {
    id,
    action: 'agent.local_account.suspend',
    category: 'accounts',
    kind: 'change',
    actor_id: 'admin:u-ada',
    actor_type: 'admin',
    actor_account_id: 'u-ada',
    actor_label: 'Ada',
    actor_deleted: false,
    actor_erased: false,
    actor_token: null,
    admin_ip: '203.0.113.9',
    target_user_id: 'acct-probe-1',
    subject_label: 'probe@example.com',
    subject_deleted: false,
    subject_erased: false,
    target_type: 'account',
    target_id: 'acct-probe-1',
    target_label: null,
    details: null,
    success: true,
    outcome: 'applied',
    result: null,
    result_at: null,
    progress_at: null,
    reason: null,
    created_at: iso(NOW - 2 * HOUR),
    ...over,
  };
}

function overview(over: Partial<AdminOverview> = {}): AdminOverview {
  return {
    generated_at: iso(NOW),
    pending_applications: { count: 3, oldest_submitted_at: iso(NOW - 10 * 24 * HOUR) },
    failed_turns: { count: 4, since: iso(NOW - 24 * HOUR), until: iso(NOW) },
    sensitive_events: [
      sensitive(9),
      sensitive(8, {
        action: 'agent.compute.allocation.policy',
        category: 'servers',
        target_user_id: null,
        subject_label: null,
        target_type: 'compute_server',
        target_id: 'alloc-1',
        actor_type: 'break_glass',
        actor_id: 'admin-token',
        actor_account_id: null,
        actor_label: null,
      }),
    ],
    ...over,
  };
}

function securityChecks(): AdminSecurityChecks {
  return {
    generated_at: iso(NOW),
    checks: [
      {
        id: 'signup',
        status: 'warning',
        signup_open: true,
        approval: 'manual',
        signup_domains: 0,
        provider_approves: false,
      },
      {
        id: 'captcha',
        status: 'failed',
        signup_open: true,
        configured: false,
        site_key_set: false,
      },
      { id: 'alert_webhook', status: 'passed', setting: 'alert_webhook_url', configured: true },
      { id: 'status_page', status: 'passed', setting: 'site.status_url', configured: true },
      {
        id: 'admin_token_use',
        status: 'passed',
        token_set: true,
        actions: 0,
        latest_at: null,
        since: iso(NOW - 7 * 24 * HOUR),
      },
      { id: 'weak_credentials', status: 'passed', credentials: [], minimum_bytes: 32 },
    ],
  };
}

function allocation(over: Partial<ComputeAllocation>): ComputeAllocation {
  return {
    ...allocationFields,
    id: 'alloc-1',
    name: 'cloudlab-a',
    provider_id: 'cloudlab',
    state: 'ready',
    external_id: 'exp-1',
    expires_at: iso(NOW + 147 * HOUR + 12 * 60_000),
    observed_at: iso(NOW),
    created_at: iso(NOW - 48 * HOUR),
    revision: 1,
    allowed_actions: [],
    blocked_reasons: [],
    nodes: [{ ...nodeAddress, id: 'node-1', name: 'node-1', hosts: ['compute-a'] }],
    policy: {} as ComputeAllocation['policy'],
    ...over,
  };
}

function inventory(): ComputeServerSnapshot {
  return {
    allocations: [
      allocation({}),
      allocation({
        id: 'alloc-2',
        name: 'cloudlab-b',
        expires_at: iso(NOW + 5 * HOUR),
        nodes: [{ ...nodeAddress, id: 'node-2', name: 'node-2', hosts: ['compute-b'] }],
      }),
      allocation({ id: 'alloc-3', name: 'released-c', state: 'terminated', nodes: [] }),
    ],
    hosts: [
      {
        ...hostFields,
        host: 'compute-a',
        compute_node_id: 'node-1',
        allocation_id: 'alloc-1',
        retained_groups: 1,
        status: 'online',
      },
      {
        ...hostFields,
        host: 'compute-b',
        compute_node_id: 'node-2',
        allocation_id: 'alloc-2',
        retained_groups: 0,
        status: 'offline',
      },
      {
        ...hostFields,
        host: 'lab-box',
        compute_node_id: null,
        allocation_id: null,
        retained_groups: 2,
        status: 'online',
      },
    ],
    active_host: null,
    observed_at: iso(NOW),
  };
}

function pool(): AgentRunnerHostPool {
  return {
    execution_profile: 'trusted-v1',
    hosts: [],
    active_host: null,
    runtime_versions: {},
    host_settings: {},
    host_setting_definitions: [],
    observed_at: iso(NOW),
  } as unknown as AgentRunnerHostPool;
}

function aggregate(runs: number, tokens: number | null, over: Partial<AdminUsageAggregate> = {}) {
  const reported = {
    tokens_in: tokens,
    tokens_out: 0,
    cache_read: null,
    cache_write: null,
    reasoning: null,
  };
  return {
    run_count: runs,
    totals: tokens === null ? null : reported,
    unknown_rows: null,
    status_counts: { available: runs, partial: 0, pending: 0, unavailable: 0 },
    active_runs: 0,
    ...over,
  } as AdminUsageAggregate;
}

const DAY = 24 * HOUR;

function topUsers(
  over: Partial<AdminOverviewTopUsers> = {},
  until: number = NOW,
): AdminOverviewTopUsers {
  return {
    generated_at: iso(until),
    since: iso(until - 7 * DAY),
    until: iso(until),
    summary: aggregate(12, 1_200_000, {
      active_runs: 2,
      status_counts: { available: 10, partial: 0, pending: 2, unavailable: 0 },
    }),
    by_user: {
      group_count: 2,
      groups: [
        { key: 'acct-heavy', usage: aggregate(8, 1_000_000) },
        { key: null, usage: aggregate(4, null) },
      ],
      other: null,
    },
    ...over,
  };
}

const usageLink = (since: number, until: number) =>
  `/admin/usage?since=${encodeURIComponent(iso(since))}&until=${encodeURIComponent(iso(until))}`;

const card = (name: string) => screen.getByRole('region', { name });

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
  vi.mocked(getAdminOverview).mockResolvedValue(overview());
  vi.mocked(getComputeServers).mockResolvedValue(inventory());
  vi.mocked(getAgentRunnerHosts).mockResolvedValue(pool());
  vi.mocked(getAdminOverviewTopUsers).mockResolvedValue(topUsers());
  vi.mocked(getSecurityChecks).mockResolvedValue(securityChecks());
});
afterEach(() => {
  cleanup();
  account.signedIn = undefined;
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe('the admin Overview', () => {
  it('names the tab', async () => {
    render(<AdminOverviewPage />);
    await waitFor(() => expect(document.title).toMatch(/^Overview · Admin/));
  });

  it("counts the waiting applications, says how long the oldest waited, and opens the Users page's Waiting view", async () => {
    render(<AdminOverviewPage />);
    const pending = card('Waiting for approval');
    expect(await within(pending).findByText('3')).toBeInTheDocument();
    expect(pending).toHaveTextContent('The oldest has waited10 days');
    expect(
      within(pending).getByRole('link', { name: 'Review: Waiting for approval' }),
    ).toHaveAttribute('href', '/admin/users?status=pending');
  });

  it('counts failed turns and opens exactly those turns in Activity', async () => {
    render(<AdminOverviewPage />);
    const failed = card('Failed turns');
    expect(await within(failed).findByText('4')).toBeInTheDocument();
    expect(failed).toHaveTextContent('Last 24 hours');
    const href = within(failed)
      .getByRole('link', { name: 'Open in Activity: Failed turns' })
      .getAttribute('href');
    const url = new URL(href ?? '', 'https://agent.example');
    expect(url.pathname).toBe('/admin/activity');
    expect(Object.fromEntries(url.searchParams)).toEqual({
      level: 'turns',
      since: iso(NOW - 24 * HOUR),
      until: iso(NOW),
      state: 'failed',
    });
  });

  it('shows which servers are not online and the leases that end first', async () => {
    render(<AdminOverviewPage />);
    const servers = card('Servers');
    const headline = (await within(servers).findByText(/of 3 online/)).closest('dd');
    expect(headline).toHaveTextContent('2 of 3 online');
    const down = within(servers).getByRole('list', { name: 'Servers not online' });
    expect(
      within(down)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual(['cloudlab-bOffline']);
    const leases = within(servers).getByRole('list', { name: 'Leases ending first' });
    expect(
      within(leases)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual(['cloudlab-b5h 0m left', 'cloudlab-a147h 12m left']);
    expect(within(servers).getByRole('link', { name: 'Open Servers: Servers' })).toHaveAttribute(
      'href',
      '/admin/servers',
    );
  });

  it('ranks the top token users of the last 7 days, says what is not final, and opens Usage for that week', async () => {
    vi.mocked(lookupAccounts).mockResolvedValueOnce({
      accounts: [{ id: 'acct-heavy', email: 'heavy@example.edu' } as AccountEntry],
    });
    render(<AdminOverviewPage />);
    const users = card('Top token users');
    const heavy = await within(users).findByRole('link', { name: 'heavy@example.edu' });
    expect(heavy).toHaveAttribute('href', '/admin/users/acct-heavy');
    fireEvent.focus(heavy);
    expect(within(users).getByRole('group', { name: 'About heavy@example.edu' })).toHaveTextContent(
      'acct-heavy',
    );
    fireEvent.focusIn(document.body);
    expect(within(users).getByRole('row', { name: /heavy@example.edu/ })).toHaveTextContent(
      'heavy@example.edu81M',
    );
    const unknown = within(users).getByRole('row', { name: /Unknown user/ });
    expect(within(unknown).queryByRole('link')).toBeNull();
    expect(unknown).toHaveTextContent('Unknown user4—');
    expect(users).toHaveTextContent(
      'Not final: 2 turns queued or running · 2 turns not fully counted.',
    );
    expect(
      within(users).getByRole('link', { name: 'Open Usage: Top token users' }),
    ).toHaveAttribute('href', usageLink(NOW - 7 * DAY, NOW));
    expect(within(users).getByText('Last 7 days')).toHaveAttribute(
      'title',
      expect.stringContaining('Turns created from '),
    );
  });

  it('counts the week up to each read, so Retry after hours open shows and links to the new week', async () => {
    vi.mocked(getAdminOverviewTopUsers).mockRejectedValueOnce(
      new Error('Usage could not be read right now. Please try again.'),
    );
    render(<AdminOverviewPage />);
    const users = card('Top token users');
    expect(await within(users).findByRole('alert')).toHaveTextContent(
      /^Usage could not be read right now\. Please try again\.Retry$/,
    );
    expect(
      within(users).getByRole('link', { name: 'Open Usage: Top token users' }),
    ).toHaveAttribute('href', '/admin/usage');

    // The tab stays open for five hours; the server counts the week up to the retry.
    const later = NOW + 5 * HOUR;
    vi.setSystemTime(later);
    vi.mocked(getAdminOverviewTopUsers).mockResolvedValueOnce(topUsers({}, later));
    fireEvent.click(within(users).getByRole('button', { name: 'Retry' }));

    expect(await within(users).findByText('acct-heavy')).toBeInTheDocument();
    expect(getAdminOverviewTopUsers).toHaveBeenCalledTimes(2);
    expect(
      within(users).getByRole('link', { name: 'Open Usage: Top token users' }),
    ).toHaveAttribute('href', usageLink(later - 7 * DAY, later));
  });

  it('lists recent sensitive actions, each opening its history in the audit log', async () => {
    render(<AdminOverviewPage />);
    const actions = card('Sensitive actions');
    const suspended = await within(actions).findByRole('link', {
      name: 'Suspended probe@example.com (…robe-1)',
    });
    expect(suspended).toHaveAttribute('href', '/admin/audit?user=acct-probe-1');
    const policy = within(actions).getByRole('link', { name: /lease/i });
    expect(policy).toHaveAttribute(
      'href',
      '/admin/audit?target_type=compute_server&target_id=alloc-1',
    );
    // Access that belongs to no account is the shared ADMIN_TOKEN.
    expect(actions).toHaveTextContent('Shared recovery token');
    expect(
      within(actions).getByRole('link', { name: 'Open audit log: Sensitive actions' }),
    ).toHaveAttribute('href', '/admin/audit');
  });

  it('lists every security check, failed or passed, from its own read', async () => {
    render(<AdminOverviewPage />);
    const checklist = card('Security checklist');
    const rows = await within(checklist).findAllByRole('listitem');
    expect(rows.map((row) => row.textContent?.split('.')[0])).toEqual([
      'WarningPublic sign-upOn',
      'FailedCaptchaNot set up while public sign-up is on',
      'PassedAlert webhookSet',
      'PassedStatus pageSet',
      'PassedShared admin tokenADMIN_TOKEN is set and was not used in the last 7 days',
      'PassedCredential lengthADMIN_TOKEN is at least 32 bytes, or not set',
    ]);
    expect(checklist).toHaveTextContent('1 failed · 1 warning · 4 passed');
    expect(getSecurityChecks).toHaveBeenCalledTimes(1);
  });

  it('lists first what needs an administrator, each line opening where it is resolved', async () => {
    render(<AdminOverviewPage />);
    const attention = card('Needs attention');
    await within(attention).findByText(/security check failed/);
    await within(attention).findByText(/servers not online/);
    expect(
      within(attention)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual([
      '3 applications waiting for review, the oldest for 10 daysReview',
      '4 turns created in the last 24 hours failedOpen in Activity',
      '1 of 3 servers not online: cloudlab-b (Offline)Open Servers',
      '1 security check failed: CaptchaSee the checks',
      '1 security check has a warning: Public sign-upSee the checks',
    ]);
    expect(
      within(attention).getByRole('link', { name: 'Review: Waiting for approval' }),
    ).toHaveAttribute('href', '/admin/users?status=pending');
    // The lines about checks open the checklist on this page.
    const checks = within(attention).getAllByRole('link', {
      name: 'See the checks: Security checklist',
    });
    expect(checks[0]).toHaveAttribute('href', '#overview-security');
    expect(
      within(card('Security checklist')).getByRole('heading', { name: 'Security checklist' }),
    ).toHaveAttribute('id', 'overview-security');
  });

  it('shows the headline figures in one strip, each opening the page of its area', async () => {
    render(<AdminOverviewPage />);
    const strip = screen.getByLabelText('Headline figures');
    const figure = (name: string) => within(strip).findByRole('link', { name });
    expect(await figure('Waiting for approval: 3')).toHaveAttribute(
      'href',
      '/admin/users?status=pending',
    );
    expect((await figure('Failed turns: 4')).getAttribute('href')).toContain('state=failed');
    expect(await figure('Servers online: 2 of 3')).toHaveAttribute('href', '/admin/servers');
    expect(await figure('Turns: 12')).toHaveAttribute('href', usageLink(NOW - 7 * DAY, NOW));
    expect(await figure('Tokens: 1.2M')).toHaveAttribute('title', '1,200,000 tokens');
    expect(await figure('Security checks passed: 4 of 6')).toHaveAttribute(
      'href',
      '#overview-security',
    );
  });

  it('says in one line when nothing needs attention', async () => {
    vi.mocked(getAdminOverview).mockResolvedValue(
      overview({
        pending_applications: { count: 0, oldest_submitted_at: null },
        failed_turns: { count: 0, since: iso(NOW - 24 * HOUR), until: iso(NOW) },
      }),
    );
    vi.mocked(getComputeServers).mockResolvedValue({
      allocations: [],
      hosts: [],
      active_host: null,
      observed_at: iso(NOW),
    });
    const calm = securityChecks();
    vi.mocked(getSecurityChecks).mockResolvedValue({
      ...calm,
      checks: calm.checks.map((check) => ({ ...check, status: 'passed' })),
    } as AdminSecurityChecks);
    render(<AdminOverviewPage />);
    const attention = card('Needs attention');
    expect(await within(attention).findByText('Nothing needs attention.')).toBeInTheDocument();
    expect(within(attention).queryByRole('listitem')).toBeNull();
  });

  it('says what it could not check when a read failed, and does not call the rest clear', async () => {
    vi.mocked(getComputeServers).mockRejectedValue(new Error('Inventory unavailable'));
    render(<AdminOverviewPage />);
    const attention = card('Needs attention');
    expect(
      await within(attention).findByText('Not checked, because the read failed: servers.'),
    ).toBeInTheDocument();
    expect(within(attention).queryByText('Nothing needs attention.')).toBeNull();
    const strip = screen.getByLabelText('Headline figures');
    expect(within(strip).getByText('Could not load')).toBeInTheDocument();
  });

  it('says so when there is nothing to show', async () => {
    vi.mocked(getAdminOverview).mockResolvedValue(
      overview({
        pending_applications: { count: 0, oldest_submitted_at: null },
        failed_turns: { count: 0, since: iso(NOW - 24 * HOUR), until: iso(NOW) },
        sensitive_events: [],
      }),
    );
    vi.mocked(getComputeServers).mockResolvedValue({
      allocations: [],
      hosts: [],
      active_host: null,
      observed_at: iso(NOW),
    });
    vi.mocked(getAdminOverviewTopUsers).mockResolvedValue(
      topUsers({
        summary: aggregate(0, null),
        by_user: { group_count: 0, groups: [], other: null },
      }),
    );
    render(<AdminOverviewPage />);
    expect(await screen.findByText('No applications are waiting.')).toBeInTheDocument();
    expect(
      screen.getByText('No turn created in the last 24 hours has failed.'),
    ).toBeInTheDocument();
    expect(await screen.findByText('No servers yet.')).toBeInTheDocument();
    expect(
      await screen.findByText('No turns were created in the last 7 days.'),
    ).toBeInTheDocument();
    expect(screen.getByText('No sensitive actions recorded.')).toBeInTheDocument();
  });

  it('shows each card loading on its own', async () => {
    vi.mocked(getAdminOverviewTopUsers).mockReturnValue(new Promise(() => {}));
    render(<AdminOverviewPage />);
    expect(await within(card('Failed turns')).findByText('4')).toBeInTheDocument();
    expect(within(card('Top token users')).getByRole('status')).toHaveTextContent('Loading…');
  });

  it('keeps the other cards when one read fails, and Retry reads that card again', async () => {
    vi.mocked(getComputeServers).mockRejectedValueOnce(new Error('Inventory unavailable'));
    render(<AdminOverviewPage />);
    const servers = card('Servers');
    expect(await within(servers).findByRole('alert')).toHaveTextContent(
      /^Inventory unavailableRetry$/,
    );
    expect(within(card('Waiting for approval')).getByText('3')).toBeInTheDocument();
    expect(await within(card('Top token users')).findByText('acct-heavy')).toBeInTheDocument();

    fireEvent.click(within(servers).getByRole('button', { name: 'Retry' }));

    expect(await within(servers).findByText(/of 3 online/)).toBeInTheDocument();
    expect(within(servers).queryByRole('alert')).toBeNull();
    expect(getAdminOverview).toHaveBeenCalledTimes(1);
  });

  const FROM_OVERVIEW = ['Waiting for approval', 'Failed turns', 'Sensitive actions'];

  it('says once why the read three cards share failed, and Retry fills them all', async () => {
    vi.mocked(getAdminOverview).mockRejectedValueOnce(new Error('Database unavailable'));
    render(<AdminOverviewPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent(/^Database unavailableRetry$/);
    for (const name of FROM_OVERVIEW)
      expect(within(card(name)).getByText('Could not be read.')).toBeInTheDocument();
    expect(await within(card('Servers')).findByText(/of 3 online/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await within(card('Failed turns')).findByText('4')).toBeInTheDocument();
    expect(within(card('Waiting for approval')).getByText('3')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('says once that what those cards show is from before a later read that failed', async () => {
    // Answers are kept between visits for an account that is signed in.
    account.signedIn = 'u-me';
    render(<AdminOverviewPage />);
    expect(await within(card('Failed turns')).findByText('4')).toBeInTheDocument();
    cleanup();
    vi.mocked(getAdminOverview).mockRejectedValueOnce(new Error('Database unavailable'));
    render(<AdminOverviewPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Database unavailable. The applications, failed turns and sensitive actions below are from the previous read.',
    );
    expect(within(card('Failed turns')).getByText('4')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Retry' })).toHaveLength(1);
  });

  it('withholds everything once the session loses admin access', async () => {
    vi.mocked(getAdminOverviewTopUsers).mockRejectedValue(
      new APIError('forbidden', 'Forbidden', 403),
    );
    render(<AdminOverviewPage />);
    expect(
      await screen.findByRole('heading', { name: 'Admin access required' }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Waiting for approval' })).toBeNull();
  });
});
