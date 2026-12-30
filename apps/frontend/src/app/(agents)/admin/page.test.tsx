// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AdminAuditLogResponse } from '@/lib/api/admin';
import type { Configuration } from '@/lib/api/adminConfiguration';
import type { AdminOverview } from '@/lib/api/adminOverview';
import type { AdminSandboxesPage } from '@/lib/api/adminSandboxes';
import type { AdminUsage, AdminUsageAggregate, AdminUsageDay } from '@/lib/api/adminUsage';
import type { ComputeServerSnapshot } from '@/lib/api/compute';
import type { AdminQueueStatus } from '@/lib/api/queueStatus';
import {
  allocation,
  auditEntry,
  OVERVIEW_NOW as NOW,
  quietOverview,
  securityChecks,
} from '@/test/adminOverview';
import { accountIdentity } from '@/test/accounts';
import { autoscalingPool } from '@/test/autoscaling';
import { renewalPolicy, serverHost } from '@/test/compute';
import { runnerHost } from '@/test/runnerHost';
import { runnerPool } from '@/test/runnerPool';
import { inTimeZone } from '@/test/timeZone';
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
  getSecurityChecks: vi.fn(),
}));
vi.mock('@/lib/api/adminConfiguration', () => ({ getConfiguration: vi.fn() }));
vi.mock('@/lib/api/adminUsage', () => ({ getAdminUsage: vi.fn() }));
vi.mock('@/lib/api/adminSandboxes', () => ({ getAdminSandboxes: vi.fn() }));
vi.mock('@/lib/api/queueStatus', () => ({ getAdminQueueStatus: vi.fn() }));
vi.mock('@/lib/api/compute', () => ({
  getCloudLabAutoscaling: vi.fn(),
  getComputeServers: vi.fn(),
  getComputeOperations: vi.fn(),
  getComputeConnections: vi.fn(),
}));
vi.mock('@/lib/api/admin', () => ({ getAgentRunnerHosts: vi.fn(), listAdminAuditLog: vi.fn() }));

import { lookupAccounts } from '@/lib/api/accountLookup';
import type { AccountEntry } from '@/lib/api/accounts';
import { getAgentRunnerHosts, listAdminAuditLog } from '@/lib/api/admin';
import { getAdminOverview, getSecurityChecks } from '@/lib/api/adminOverview';
import { getAdminSandboxes } from '@/lib/api/adminSandboxes';
import { getConfiguration } from '@/lib/api/adminConfiguration';
import { getAdminUsage } from '@/lib/api/adminUsage';
import {
  getCloudLabAutoscaling,
  getComputeConnections,
  getComputeOperations,
  getComputeServers,
} from '@/lib/api/compute';
import { getAdminQueueStatus } from '@/lib/api/queueStatus';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { configurationOf, SETTINGS_PAGES } from '@/test/settings';

import { adminQueueQuery } from './adminReads';
import AdminOverviewPage from './page';
import { dateTime } from '@/components/features/admin/dates';

// The page shows times in the reader's zone.
inTimeZone('UTC');

const HOUR = 3_600_000;
const DAY = 24 * HOUR;
const iso = (time: number) => new Date(time).toISOString();

const SETTINGS: Configuration = { ...configurationOf(), pages: [] };

const QUEUE: AdminQueueStatus = {
  alarm: '',
  queue: {},
  servers_to_update: [],
  removed_servers: [],
  checked_at: iso(NOW),
};

const RENEWED = { management_mode: 'manage', policy: renewalPolicy({ enabled: true }) } as const;

/** One server is online, one is paused and one was added by hand. Nothing is wrong with them. */
function inventory(): ComputeServerSnapshot {
  return {
    allocations: [
      allocation('elm', { ...RENEWED, expires_at: iso(NOW + 6 * DAY + HOUR) }),
      allocation('oak', { ...RENEWED, expires_at: iso(NOW + 40 * HOUR) }),
      allocation('gone', { state: 'terminated', expires_at: iso(NOW + HOUR) }),
    ],
    hosts: [
      serverHost('elm-host', 'online', { allocation_id: 'elm' }),
      serverHost('oak-host', 'draining', { allocation_id: 'oak' }),
      serverHost('lab-box', 'online'),
    ],
    active_host: null,
    observed_at: iso(NOW),
  };
}

function aggregate(turns: number, tokens: number | null, over: Partial<AdminUsageAggregate> = {}) {
  return {
    run_count: turns,
    totals: tokens === null ? null : { tokens_in: tokens, tokens_out: 0 },
    status_counts: { available: turns, partial: 0, pending: 0, unavailable: 0 },
    active_runs: 0,
    ...over,
  } as AdminUsageAggregate;
}

/** The UTC days that a window touches, the first and last only in part. */
function days(since: number, until: number): AdminUsageDay[] {
  const start = Math.floor(since / DAY) * DAY;
  return Array.from({ length: Math.ceil((until - start) / DAY) }, (_, index) => {
    const day = start + index * DAY;
    return {
      date: iso(day).slice(0, 10),
      since: iso(Math.max(day, since)),
      until: iso(Math.min(day + DAY, until)),
      usage: aggregate(index, index * 1000),
    };
  });
}

function week({ since, until }: { since?: string; until?: string }): AdminUsage {
  return {
    summary: aggregate(1204, 24_900_000, {
      active_runs: 2,
      status_counts: { available: 1202, partial: 0, pending: 2, unavailable: 0 },
    }),
    days: days(Date.parse(since ?? ''), Date.parse(until ?? '')),
    by_model: { group_count: 0, groups: [], other: null },
    by_user: {
      group_count: 2,
      groups: [
        { key: 'acct-heavy', usage: aggregate(8, 1_000_000) },
        { key: null, usage: aggregate(1, null) },
      ],
      other: null,
    },
    provided_cost: {
      first_day: '2026-12-14',
      last_day: '2026-12-21',
      requests: 9,
      estimated_requests: 0,
      unpriced_requests: 0,
      cost_microusd: 61_400_000,
      by_user: {},
      by_model: {},
      by_day: [],
      previous: {
        cost_microusd: 0,
        first_day: '2026-12-06',
        last_day: '2026-12-13',
        requests: 0,
        unpriced_requests: 0,
      },
    },
    accounts: {},
  };
}

const NOTHING_LOST: AdminAuditLogResponse = {
  entries: [],
  next_before: null,
  write_failures: { count: 0, latest_at: null },
};

/** Running sandboxes, each by the turns and the operations at work in it. */
const sandboxes = (...busy: [turns: number, operations: number][]) =>
  ({
    mode: 'snapshot',
    observed_at: iso(NOW),
    sandboxes: busy.map(([turns, operations], index) => ({
      id: `s-${index}`,
      state: 'running',
      active_attempt_count: turns,
      active_operation_count: operations,
      host: 'elm-host',
      host_last_heartbeat_at: iso(NOW),
    })),
    next_cursor: null,
    change_cursor: null,
  }) as unknown as AdminSandboxesPage;

const usageLink = (since: number, until: number) =>
  `/admin/usage?since=${encodeURIComponent(iso(since))}&until=${encodeURIComponent(iso(until))}`;
const WEEK_LINK = usageLink(NOW - 7 * DAY, NOW);

/** Answers with these servers, and with the pool of their hosts. */
function answerServers(servers: ComputeServerSnapshot) {
  vi.mocked(getComputeServers).mockResolvedValue(servers);
  vi.mocked(getAgentRunnerHosts).mockResolvedValue(
    runnerPool({
      execution_profile: 'trusted-v1',
      hosts: servers.hosts.map(({ host, status }) => runnerHost({ host, status })),
      observed_at: servers.observed_at,
    }),
  );
}

const part = (name: string) => screen.findByRole('region', { name });
const texts = (scope: HTMLElement) =>
  within(scope)
    .getAllByRole('listitem')
    .map((item) => item.textContent);

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
  vi.mocked(getAdminOverview).mockResolvedValue(
    quietOverview({ turns: { running: 2, waiting: 1 }, sensitive_events: [auditEntry(9)] }),
  );
  vi.mocked(getSecurityChecks).mockResolvedValue(securityChecks());
  vi.mocked(getConfiguration).mockResolvedValue(SETTINGS);
  vi.mocked(getAdminQueueStatus).mockResolvedValue(QUEUE);
  answerServers(inventory());
  vi.mocked(getComputeOperations).mockResolvedValue({ operations: [] });
  vi.mocked(getCloudLabAutoscaling).mockResolvedValue(autoscalingPool());
  vi.mocked(getComputeConnections).mockResolvedValue({ connections: [] });
  vi.mocked(listAdminAuditLog).mockResolvedValue(NOTHING_LOST);
  vi.mocked(getAdminSandboxes).mockResolvedValue(sandboxes([1, 0], [0, 0], [0, 2]));
  vi.mocked(getAdminUsage).mockImplementation(async (filters) => week(filters));
});
afterEach(() => {
  cleanup();
  account.signedIn = undefined;
  appQueryClient.clear();
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe('the admin Overview', () => {
  it('names the tab, says when it was read and draws its headings before anything is', async () => {
    vi.mocked(getComputeOperations).mockReturnValue(new Promise(() => {}));
    render(<AdminOverviewPage />);
    expect(screen.getByRole('heading', { level: 1, name: 'Overview' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Loading…');
    const outline = document.querySelector<HTMLElement>('[data-outline]');
    for (const heading of [
      'Needs attention',
      'Turns per day',
      'Most active users',
      'Leases ending first',
      'Recent changes',
    ])
      expect(within(outline!).getByText(heading)).toBeInTheDocument();
    expect(within(outline!).getByText('Turns running')).toBeInTheDocument();
    expect(await screen.findByText(/^Updated/)).toHaveTextContent('Updated just now');
    expect(document.title).toMatch(/^Overview · Admin/);
  });

  it('says in one line when nothing needs attention', async () => {
    render(<AdminOverviewPage />);
    const attention = await part('Needs attention');
    expect(attention).toHaveTextContent(/^Needs attentionNothing needs attention$/);
    expect(within(attention).queryByRole('listitem')).toBeNull();
  });

  it('has a line for each thing that does, with a button that leads to it', async () => {
    vi.mocked(getAdminOverview).mockResolvedValue(
      quietOverview({
        pending_applications: {
          count: 1,
          oldest_submitted_at: iso(NOW - 3 * DAY),
          names: ['Cleo Ferris'],
        },
      }),
    );
    vi.mocked(getSecurityChecks).mockResolvedValue(
      securityChecks({
        id: 'weak_credentials',
        status: 'failed',
        credentials: ['ADMIN_TOKEN'],
        minimum_bytes: 32,
      }),
    );
    render(<AdminOverviewPage />);
    const attention = await part('Needs attention');
    const review = within(attention).getByRole('link', {
      name: 'Review: 1 person is waiting for approval',
    });
    expect(review).toHaveAttribute('href', '/admin/users?status=pending');
    expect(within(attention).getByText('Cleo Ferris · has waited 3 days')).toBeInTheDocument();
    const guide = within(attention).getByRole('link', { name: /^Open: Security check failed/ });
    expect(guide).toHaveAttribute('target', '_blank');
    expect(texts(attention)).toHaveLength(2);
    expect(within(attention).queryByText('Nothing needs attention')).toBeNull();
  });

  it('says when the first applied over the line, and with the focus on its button', async () => {
    const applied = iso(NOW - 3 * DAY);
    vi.mocked(getAdminOverview).mockResolvedValue(
      quietOverview({ pending_applications: { count: 2, oldest_submitted_at: applied } }),
    );
    render(<AdminOverviewPage />);
    const attention = await part('Needs attention');
    const hint = `The first applied ${dateTime(applied)}`;
    expect(within(attention).getByText(/^2 people are waiting/)).toHaveAttribute(
      'title',
      expect.stringMatching(new RegExp(`^${hint}`)),
    );
    const review = within(attention).getByRole('link', { name: /^Review: 2 people/ });
    expect(review).toHaveAccessibleDescription(new RegExp(`^${hint}`));
  });

  it('gives each button a name of its own, by the server or the sandbox it opens', async () => {
    const servers = ['elm', 'maple', 'oak'];
    answerServers({
      ...inventory(),
      allocations: servers.map((id) => allocation(id, { expires_at: iso(NOW + 2 * DAY + HOUR) })),
      hosts: servers.map((id) =>
        serverHost(`${id}-host`, 'online', { allocation_id: id, status: 'offline' }),
      ),
    });
    vi.mocked(getAdminOverview).mockResolvedValue(
      quietOverview({
        unfinished_deletions: {
          count: 3,
          oldest: ['sbx_1', 'sbx_2', 'sbx_3'].map((sandbox_id) => ({
            sandbox_id,
            requested_at: iso(NOW - DAY),
          })),
        },
      }),
    );
    render(<AdminOverviewPage />);
    const buttons = within(await part('Needs attention')).getAllByRole('link');
    expect(buttons.map((button) => button.getAttribute('aria-label'))).toEqual([
      ...servers.map((name) => `Open: Server ${name} is offline`),
      ...servers.map((name) => `Open: Lease of ${name} ends in 2 days`),
      ...[1, 2, 3].map((id) => `Open: A sandbox deletion has not finished: sbx_${id}`),
    ]);
  });

  it('shows six figures, each opening the page behind it', async () => {
    render(<AdminOverviewPage />);
    const strip = await screen.findByLabelText('Headline figures');
    const figure = (name: string) => within(strip).findByRole('link', { name });
    expect(await figure('Turns running 2 of 9')).toHaveAttribute(
      'href',
      '/admin/activity?level=turns&days=90&state=running',
    );
    expect(await figure('Sandboxes 3')).toHaveAttribute('href', '/admin/sandboxes');
    expect(await figure('Servers online 2 of 3')).toHaveAttribute('href', '/admin/servers');
    expect(await figure('Turns 1,204')).toHaveAttribute('href', WEEK_LINK);
    const tokens = await figure('Tokens 24.9M');
    expect(tokens).toHaveAttribute('title', '24,900,000 tokens');
    const cost = await figure('Estimated cost $61.40');
    expect(cost).toHaveAttribute('href', WEEK_LINK);
    expect(cost.title).toMatch(/An estimate, not a bill/);
    const notes = [...strip.querySelectorAll('dd:last-child')].map((note) => note.textContent);
    expect(notes).toEqual(['1 waiting', '1 idle', '1 paused', ...Array(3).fill('Last 7 days')]);
  });

  it('does not call a sandbox idle whose server has stopped answering', async () => {
    const answer = sandboxes([0, 0], [0, 0]);
    answer.sandboxes[1] = {
      ...answer.sandboxes[1],
      host: 'maple-host',
      host_last_heartbeat_at: iso(NOW - HOUR),
    };
    vi.mocked(getAdminSandboxes).mockResolvedValue(answer);
    render(<AdminOverviewPage />);
    const strip = await screen.findByLabelText('Headline figures');
    expect(await within(strip).findByText('1 idle')).toBeInTheDocument();
  });

  it('draws one bar for each day, with its count, that opens those turns', async () => {
    render(<AdminOverviewPage />);
    const chart = await part('Turns per day');
    const bars = await within(chart).findAllByRole('listitem');
    // Seven days that end at noon touch eight.
    expect(bars.map((bar) => bar.textContent)).toEqual([
      '014 Dec',
      '115 Dec',
      '216 Dec',
      '317 Dec',
      '418 Dec',
      '519 Dec',
      '620 Dec',
      '721 Dec',
    ]);
    const today = within(chart).getByRole('link', { name: '21 Dec (part of the day): 7 turns' });
    const url = new URL(today.getAttribute('href') ?? '', 'https://agent.example');
    expect(url.pathname).toBe('/admin/activity');
    expect(url.searchParams.get('since')).toBe('2026-12-21T00:00:00.000Z');
    // Activity opens at sessions, and the bar counts turns.
    expect(url.searchParams.get('level')).toBe('turns');
    expect(within(chart).getByRole('link', { name: 'Usage: Turns per day' })).toHaveAttribute(
      'href',
      WEEK_LINK,
    );
  });

  it('ranks the most active users, and says behind the (i) what is not final', async () => {
    vi.mocked(lookupAccounts).mockResolvedValueOnce({
      accounts: [{ id: 'acct-heavy', email: 'heavy@example.edu' } as AccountEntry],
    });
    render(<AdminOverviewPage />);
    const users = await part('Most active users');
    const heavy = await within(users).findByRole('link', { name: 'heavy@example.edu' });
    expect(heavy).toHaveAttribute('href', '/admin/users/acct-heavy');
    const [first, unknown] = within(users).getAllByRole('listitem');
    expect(first).toHaveTextContent(/8 turns1M$/);
    expect(unknown).toHaveTextContent('Unknown user1 turn—');
    fireEvent.click(within(users).getByRole('button', { name: 'About Most active users' }));
    expect(await screen.findByText(/Not final: 2 turns queued or running/)).toBeInTheDocument();
    expect(
      screen.getByText(/^14 Dec 2026, 12:00:00 UTC to 21 Dec 2026, 12:00:00 UTC$/),
    ).toBeVisible();
  });

  it('lists the leases that end first on one axis, each opening its server', async () => {
    render(<AdminOverviewPage />);
    const leases = await part('Leases ending first');
    await within(leases).findAllByText('Renews itself');
    expect(texts(leases)).toEqual(['oak40 hours leftRenews itself', 'elm6 days leftRenews itself']);
    expect(within(leases).getByRole('link', { name: 'oak' })).toHaveAttribute(
      'href',
      '/admin/servers/oak/lease',
    );
    const bars = [...leases.querySelectorAll<HTMLElement>('[data-lease-bar]')];
    expect(bars.map(({ style }) => Math.round(parseFloat(style.width)))).toEqual([12, 43]);
    expect(within(leases).getByText('14 days')).toBeInTheDocument();
  });

  it('calls out a lease that nothing renews, and claims no renewal until those are read', async () => {
    let answer!: (read: { operations: [] }) => void;
    vi.mocked(getComputeOperations).mockReturnValue(new Promise((resolve) => (answer = resolve)));
    answerServers({
      ...inventory(),
      allocations: [
        allocation('elm', { ...RENEWED, expires_at: iso(NOW + 5 * DAY + HOUR) }),
        allocation('oak', { expires_at: iso(NOW + 2 * DAY + HOUR) }),
      ],
    });
    render(<AdminOverviewPage />);
    const leases = await part('Leases ending first');
    expect(texts(leases)).toEqual(['oak2 days leftDoes not renew', 'elm5 days left']);
    await act(async () => answer({ operations: [] }));
    expect(texts(leases)).toEqual(['oak2 days leftDoes not renew', 'elm5 days leftRenews itself']);
    const said = (words: string) => within(leases).getByText(words).parentElement;
    expect(said('2 days left')).toHaveClass('text-status-warning');
    expect(said('5 days left')).not.toHaveClass('text-status-warning');
  });

  it('lists the changes that matter most, and leads to the others', async () => {
    const sent = [
      auditEntry(19, {
        action: 'agent.settings.update',
        target_user_id: null,
        subject_label: null,
        target_type: 'setting',
        target_id: 'application',
        actor_type: 'break_glass',
        actor_id: 'admin-token',
        actor_account_id: null,
        actor_label: null,
        details: { changes: { 'accounts.signup_enabled': { previous: false, value: true } } },
        created_at: iso(NOW - 2 * DAY),
      }),
      ...[18, 17, 16, 15, 14].map((id) => auditEntry(id, { outcome: 'refused' })),
    ];
    vi.mocked(getAdminOverview).mockResolvedValue(quietOverview({ sensitive_events: sent }));
    vi.mocked(getConfiguration).mockResolvedValue({
      ...SETTINGS,
      pages: SETTINGS_PAGES,
    });
    render(<AdminOverviewPage />);
    const changes = await part('Recent changes');
    const rows = texts(changes);
    expect(rows).toHaveLength(6);
    expect(within(changes).getByRole('link', { name: /^All changes/ })).toHaveAttribute(
      'href',
      '/admin/audit',
    );
    // Access that belongs to no account is the shared ADMIN_TOKEN.
    expect(rows[0]).toMatch(/^Changed Public sign-upOff → OnShared recovery token19 Dec, \d\d:00$/);
    expect(rows[1]).toMatch(/^RefusedSuspended probe@example\.com \(…robe-1\)Ada/);
    expect(within(changes).getAllByText('Ada')[0]).toHaveAttribute('title', 'Ada (u-ada)');
    expect(within(changes).getByRole('link', { name: 'Changed Public sign-up' })).toHaveAttribute(
      'href',
      '/admin/audit?target_type=setting&target_id=application',
    );
  });

  it('calls who made a change as the Audit log does', async () => {
    vi.mocked(lookupAccounts).mockResolvedValue({
      accounts: [
        {
          id: 'u-ada',
          status: 'active',
          identity: accountIdentity({ user_name: 'Ada Marsh', label: 'ada@example.edu' }),
        } as AccountEntry,
      ],
    });
    vi.mocked(getAdminOverview).mockResolvedValue(
      quietOverview({ sensitive_events: [auditEntry(1)] }),
    );
    render(<AdminOverviewPage />);
    const changes = await part('Recent changes');
    expect(await within(changes).findByText('Ada Marsh')).toHaveAttribute(
      'title',
      'Ada Marsh, ada@example.edu (u-ada)',
    );
  });

  /** A change of what holds an SSH key, which the log has only the ID of. */
  const keyAdded = auditEntry(11, {
    action: 'agent.compute.connection.create',
    target_type: 'compute_connection',
    target_id: 'conn-key',
    details: { connection_id: 'conn-key' },
  });
  const keyed = () =>
    vi.mocked(getComputeConnections).mockResolvedValue({
      connections: [{ id: 'conn-key', name: 'Lab key', provider_id: 'existing_ssh' }],
    } as Awaited<ReturnType<typeof getComputeConnections>>);

  it('has an outline for the name of a key until it is read', async () => {
    let answer = () => {};
    vi.mocked(getComputeConnections).mockReturnValue(
      new Promise((resolve) => (answer = () => resolve({ connections: [] }))),
    );
    vi.mocked(getAdminOverview).mockResolvedValue(quietOverview({ sensitive_events: [keyAdded] }));
    render(<AdminOverviewPage />);
    const changes = await part('Recent changes');
    const [change] = await within(changes).findAllByRole('link', { name: /^Added/ });
    expect(change).toHaveAccessibleName('Added the cloud account or SSH key conn-key');
    expect(change.querySelector('[class*="animate-pulse"]')).not.toBeNull();
    keyed();
    await act(async () => answer());
    expect(
      await within(changes).findByRole('link', { name: 'Added the SSH key Lab key' }),
    ).toBeInTheDocument();
    expect(changes.querySelector('[class*="animate-pulse"]')).toBeNull();
  });

  it('has an outline for the name of a server while it is read', async () => {
    let answer = () => {};
    vi.mocked(getComputeServers).mockReturnValue(
      new Promise((_, reject) => (answer = () => reject(new Error('Connection lost')))),
    );
    const host = 'elm-host';
    const paused = { action: 'agent.runner_host.drain', target_type: 'host', target_id: host };
    vi.mocked(getAdminOverview).mockResolvedValue(
      quietOverview({ sensitive_events: [auditEntry(12, { ...paused, details: { host } })] }),
    );
    render(<AdminOverviewPage />);
    const changes = await part('Recent changes');
    const change = await within(changes).findByRole('link', { name: `Paused new work on ${host}` });
    expect(change.querySelector('[class*="animate-pulse"]')).not.toBeNull();
    await act(async () => answer());
    expect(changes.querySelector('[class*="animate-pulse"]')).toBeNull();
  });

  it('says that the name of a key could not be read, with its ID, and reads it again', async () => {
    vi.mocked(getComputeConnections).mockRejectedValue(new Error('Connection lost'));
    vi.mocked(getAdminOverview).mockResolvedValue(quietOverview({ sensitive_events: [keyAdded] }));
    render(<AdminOverviewPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      /^Could not load the names of cloud accounts and SSH keys\. Connection lost\.Try again$/,
    );
    const changes = await part('Recent changes');
    expect(changes).toHaveTextContent('Added the cloud account or SSH key conn-key');

    keyed();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(
      await within(changes).findByRole('link', { name: 'Added the SSH key Lab key' }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(getAdminOverview).toHaveBeenCalledTimes(1);
  });

  it('outlines a week without turns as one line where the last one had none, and no other', async () => {
    const withTurns = async (filters: Parameters<typeof week>[0]) => week(filters);
    const without = async (filters: Parameters<typeof week>[0]) => ({
      ...week(filters),
      summary: aggregate(0, null),
    });
    /** How many bones stand for the turns per day while they are read. */
    const bones = async () => {
      appQueryClient.clear();
      vi.mocked(getAdminUsage).mockReturnValue(new Promise(() => {}));
      render(<AdminOverviewPage />);
      const turns = await part('Turns per day');
      const count = turns.querySelectorAll('[class*="animate-pulse"]').length;
      cleanup();
      return count;
    };
    const visit = async (answer: typeof withTurns, said: string | RegExp) => {
      vi.mocked(getAdminUsage).mockImplementation(answer);
      render(<AdminOverviewPage />);
      await screen.findAllByText(said);
      cleanup();
    };
    await visit(withTurns, '1,204');
    expect(await bones()).toBeGreaterThan(1);
    await visit(without, 'No turns in the last 7 days');
    expect(await bones()).toBe(1);
    await visit(withTurns, '1,204');
    expect(await bones()).toBeGreaterThan(1);
  });

  it('says so when there is nothing to show', async () => {
    answerServers({ ...inventory(), allocations: [], hosts: [] });
    vi.mocked(getAdminOverview).mockResolvedValue(quietOverview());
    vi.mocked(getAdminUsage).mockImplementation(async (filters) => ({
      ...week(filters),
      summary: aggregate(0, null),
      by_user: { group_count: 0, groups: [], other: null },
    }));
    render(<AdminOverviewPage />);
    const strip = await screen.findByLabelText('Headline figures');
    // The server adds up nothing for no turns, and nothing is what they used.
    expect(await within(strip).findByRole('link', { name: 'Tokens 0' })).toBeInTheDocument();
    expect(await part('Leases ending first')).toHaveTextContent('No server has a lease that ends');
    expect(await part('Recent changes')).toHaveTextContent('None of these changes yet');
    expect(await screen.findAllByText('No turns in the last 7 days')).toHaveLength(2);
    expect(screen.getByText('None added')).toBeInTheDocument();
  });
});

describe('the Overview while the service is updated', () => {
  it('stands an answer of the release before, and says what it leaves out', async () => {
    const { turns: _turns, unfinished_deletions: _deletions, ...before } = quietOverview();
    vi.mocked(getAdminOverview).mockResolvedValueOnce({
      ...before,
      pending_applications: { count: 2, oldest_submitted_at: iso(NOW - 3 * DAY) },
      failed_turns: { count: 1, since: iso(NOW - DAY), until: iso(NOW) },
    } as AdminOverview);
    render(<AdminOverviewPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not load running turns, the names of those who wait and sandbox deletions. The server did not send them.',
    );
    expect(screen.getByText('No reading').closest('div')).toHaveTextContent(
      'Turns running—No reading',
    );
    expect(texts(await part('Needs attention'))).toEqual([
      '2 people are waiting for approvalThe first has waited 3 daysReview',
      '1 turn failed in the last 24 hoursOpen',
    ]);

    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));

    expect(await screen.findByText('Nothing needs attention')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('says that the settings came without what is left to set up', async () => {
    const { setup: _setup, ...before } = SETTINGS;
    vi.mocked(getConfiguration).mockResolvedValueOnce(before);
    render(<AdminOverviewPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not load the settings left to set up. The server did not send them.',
    );
    expect(await part('Needs attention')).toHaveTextContent('Not everything could be checked');

    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));

    expect(await screen.findByText('Nothing needs attention')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('does not say that nothing needs attention when it was not sent all of it', async () => {
    const { unfinished_deletions: _deletions, ...before } = quietOverview();
    vi.mocked(getAdminOverview).mockResolvedValue(before);
    render(<AdminOverviewPage />);
    expect(await part('Needs attention')).toHaveTextContent('Not everything could be checked');
  });
});

describe('the Overview while something is slow or fails', () => {
  it('keeps saying what could not be read while it is read again in the background', async () => {
    vi.mocked(getAdminQueueStatus).mockRejectedValueOnce(new Error('Queue unavailable'));
    render(<AdminOverviewPage />);
    const notice = 'Could not load the queue. Queue unavailable.';
    expect(await screen.findByRole('alert')).toHaveTextContent(notice);
    let answer = (_status: AdminQueueStatus) => {};
    vi.mocked(getAdminQueueStatus).mockReturnValueOnce(
      new Promise((resolve) => (answer = resolve)),
    );

    act(
      () => void appQueryClient.refetchQueries({ queryKey: adminQueueQuery(undefined).queryKey }),
    );

    await waitFor(() => expect(getAdminQueueStatus).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Refresh' })).toHaveAttribute(
        'aria-disabled',
        'true',
      ),
    );
    expect(screen.getByRole('alert')).toHaveTextContent(notice);
    expect(await part('Needs attention')).toHaveTextContent('Not everything could be checked');
    await act(async () => answer(QUEUE));
    expect(await screen.findByText('Nothing needs attention')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('waits for neither the week’s usage nor the sandboxes', async () => {
    vi.mocked(getAdminUsage).mockReturnValue(new Promise(() => {}));
    vi.mocked(getAdminSandboxes).mockReturnValue(new Promise(() => {}));
    render(<AdminOverviewPage />);
    const strip = await screen.findByLabelText('Headline figures');
    expect(within(strip).getByRole('link', { name: 'Servers online 2 of 3' })).toBeInTheDocument();
    expect(within(strip).getByText('Tokens')).toBeInTheDocument();
    expect(within(strip).queryByText('Last 7 days')).toBeNull();
    expect(texts(await part('Leases ending first'))).toHaveLength(2);
    expect(within(await part('Most active users')).queryByRole('listitem')).toBeNull();
  });

  it('says once what could not be read, claims nothing of it, and Try again reads only that', async () => {
    vi.mocked(getComputeServers).mockRejectedValueOnce(new Error('Inventory unavailable'));
    render(<AdminOverviewPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      /^Could not load servers\. Inventory unavailable\.Try again$/,
    );
    expect(await part('Needs attention')).toHaveTextContent('Not everything could be checked');
    expect(await part('Leases ending first')).toHaveTextContent('Could not load.');
    expect(screen.getByText('No reading').closest('div')).toHaveTextContent(
      'Servers online—No reading',
    );

    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));

    expect(await screen.findByText('Nothing needs attention')).toBeInTheDocument();
    expect(texts(await part('Leases ending first'))).toHaveLength(2);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(getAdminOverview).toHaveBeenCalledTimes(1);
  });

  it('says that auto-scaling waits for an administrator, or that it could not be read', async () => {
    vi.mocked(getCloudLabAutoscaling).mockRejectedValueOnce(new Error('Pool unavailable'));
    render(<AdminOverviewPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      /^Could not load auto-scaling\. Pool unavailable\.Try again$/,
    );
    expect(await part('Needs attention')).toHaveTextContent('Not everything could be checked');
    expect(texts(await part('Leases ending first'))).toHaveLength(2);

    vi.mocked(getCloudLabAutoscaling).mockResolvedValue(
      autoscalingPool({}, { blocker_code: 'acquire_blocked' }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    const line = 'Auto-scaling is stopped: needs a decision';
    expect(await screen.findByRole('link', { name: `Open: ${line}` })).toHaveAttribute(
      'href',
      '/admin/servers?auto-scaling',
    );
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('keeps what an earlier visit read, and says from when it is once a later read fails', async () => {
    // Answers are kept between visits for an account that is signed in.
    account.signedIn = 'u-me';
    render(<AdminOverviewPage />);
    await part('Leases ending first');
    await screen.findByRole('link', { name: 'Turns 1,204' });
    cleanup();
    vi.setSystemTime(NOW + 2 * HOUR);
    vi.mocked(getAdminOverview).mockRejectedValueOnce(new Error('Database unavailable'));
    render(<AdminOverviewPage />);
    const then = new Date(NOW).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
    expect(await screen.findByRole('alert')).toHaveTextContent(
      `Could not refresh applications and turns. Showing ${then}.`,
    );
    expect(screen.getByRole('link', { name: 'Turns running 2 of 9' })).toBeInTheDocument();
  });

  it('counts the week up to each Refresh, and reads the rest again too', async () => {
    render(<AdminOverviewPage />);
    await screen.findByRole('link', { name: 'Turns 1,204' });
    const refresh = screen.getByRole('button', { name: 'Refresh' });
    await waitFor(() => expect(refresh).toHaveAttribute('aria-disabled', 'false'));
    const later = NOW + 5 * HOUR;
    vi.setSystemTime(later);
    fireEvent.click(refresh);
    await waitFor(() =>
      expect(screen.getByRole('link', { name: 'Usage: Turns per day' })).toHaveAttribute(
        'href',
        usageLink(later - 7 * DAY, later),
      ),
    );
    for (const read of [
      getAdminOverview,
      getSecurityChecks,
      getConfiguration,
      getAdminQueueStatus,
      getComputeOperations,
      getAdminSandboxes,
      listAdminAuditLog,
    ])
      expect(read).toHaveBeenCalledTimes(2);
  });

  it('withholds everything once the session loses admin access', async () => {
    vi.mocked(getAdminUsage).mockRejectedValue(new APIError('forbidden', 'Forbidden', 403));
    render(<AdminOverviewPage />);
    expect(
      await screen.findByRole('heading', { name: 'Admin access required' }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Needs attention' })).toBeNull();
  });
});
