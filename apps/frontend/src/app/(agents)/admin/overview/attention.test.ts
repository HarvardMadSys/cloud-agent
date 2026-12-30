import { describe, expect, it } from 'vitest';

import type { AdminQueueStatus } from '@/lib/api/queueStatus';
import type { Configuration } from '@/lib/api/adminConfiguration';
import type { ComputeAllocation, ComputeServerSnapshot } from '@/lib/api/compute';
import {
  allocation,
  OVERVIEW_NOW as NOW,
  quietOverview,
  securityChecks,
  serverOperation,
} from '@/test/adminOverview';
import { autoscalingMember, autoscalingPool } from '@/test/autoscaling';
import { renewalPolicy, serverHost } from '@/test/compute';
import { runnerHost } from '@/test/runnerHost';
import { runnerPool } from '@/test/runnerPool';
import { configurationOf } from '@/test/settings';

import { attentionItems, type AttentionReads } from './attention';
import { overviewServers } from './servers';

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
const iso = (time: number) => new Date(time).toISOString();

const UNREAD: AttentionReads = {
  queue: null,
  overview: null,
  servers: null,
  operations: null,
  pool: null,
  security: null,
  settings: null,
  audit: null,
};

const said = (read: Partial<AttentionReads>) =>
  attentionItems({ ...UNREAD, ...read }, NOW).map(
    ({ tone, text, detail }) => `${tone}: ${text}${detail ? ` | ${detail}` : ''}`,
  );

type Host = Partial<ComputeServerSnapshot['hosts'][number]> | null;

/** Servers with one host each, online unless said otherwise; null for one without a host. */
function servers(...items: [ComputeAllocation, Host?][]) {
  const hosts = items.flatMap(([{ id }, over = {}]) =>
    over === null ? [] : [serverHost(`${id}-host`, 'online', { allocation_id: id, ...over })],
  );
  const inventory: ComputeServerSnapshot = {
    allocations: items.map(([item]) => item),
    hosts,
    active_host: null,
    observed_at: iso(NOW),
  };
  return overviewServers(inventory, { pool: runnerPool(), readAtMs: 0 });
}

/** A server whose creation stopped, which it tells itself. */
function neverCame(id: string): ComputeAllocation {
  const said = { message: 'No free node.', blocked_reasons: [], can_retry: true };
  const creation = { id: `${id}-acquire`, kind: 'acquire', state: 'failed', ...said } as const;
  return allocation(id, { state: 'pending', nodes: [], creation });
}

function settings(setup: Partial<NonNullable<Configuration['setup']>>): Configuration {
  return configurationOf({}, {}, { required: true, groups: [], bootstrap_missing: [], ...setup });
}

const queue = (alarm: string, counts: Record<string, number> = {}): AdminQueueStatus => ({
  alarm,
  queue: counts,
  servers_to_update: [],
  removed_servers: [],
  checked_at: iso(NOW),
});

const lost = (count: number) => ({ count, latest_at: count ? iso(NOW - HOUR) : null });

describe('what needs attention', () => {
  it('has no line when nothing is waiting, failed, offline, ending or missing', () => {
    expect(
      said({
        queue: queue(''),
        overview: quietOverview({ turns: { running: 3, waiting: 2 } }),
        servers: servers([allocation('oak', { expires_at: iso(NOW + 30 * DAY) })]),
        operations: [serverOperation('oak', 'inspect')],
        pool: autoscalingPool(),
        security: securityChecks(),
        settings: settings({ required: false }),
        audit: { write_failures: lost(0) },
      }),
    ).toEqual([]);
  });

  it('starts with turns that do not start, then who waits, what is broken and what will be', () => {
    const items = attentionItems(
      {
        queue: queue('queue_not_starting', { queued: 2 }),
        overview: quietOverview({
          pending_applications: {
            count: 1,
            oldest_submitted_at: iso(NOW - 3 * DAY),
            names: ['Cleo Ferris'],
          },
          failed_turns: { ...quietOverview().failed_turns, count: 4 },
        }),
        servers: servers(
          [allocation('elm', { expires_at: iso(NOW + 2 * DAY + HOUR) })],
          [allocation('maple'), { status: 'offline' }],
        ),
        operations: [],
        pool: autoscalingPool({}, { blocker_code: 'placement_pinned' }),
        security: securityChecks({
          id: 'alert_webhook',
          status: 'warning',
          setting: 'alert_webhook_url',
          configured: false,
        }),
        settings: null,
        audit: { write_failures: lost(1) },
      },
      NOW,
    );
    expect(items.map(({ text, action, href }) => [text, action, href])).toEqual([
      ['Turns are not starting', 'Open', '/admin/servers'],
      ['1 person is waiting for approval', 'Review', '/admin/users?status=pending'],
      ['Server maple is offline', 'Open', '/admin/servers/maple'],
      [
        '4 turns failed in the last 24 hours',
        'Open',
        `/admin/activity?level=turns&since=${encodeURIComponent(iso(NOW - DAY))}&until=${encodeURIComponent(iso(NOW))}&state=failed`,
      ],
      ['Lease of elm ends in 2 days', 'Open', '/admin/servers/elm/lease'],
      ['Auto-scaling is stopped: one server is chosen', 'Open', '/admin/servers?auto-scaling'],
      ['No alert webhook', 'Set up', '/admin/settings#alert_webhook_url'],
      ['1 action is missing from the audit log', 'Open', '/admin/audit'],
    ]);
    expect(items[1].detail).toBe('Cleo Ferris · has waited 3 days');
  });

  it('names the three who have waited longest and counts the others', () => {
    const waiting = (count: number, names: string[]) =>
      said({
        overview: quietOverview({
          pending_applications: { count, oldest_submitted_at: iso(NOW - HOUR), names },
        }),
      });
    const names = ['Cleo Ferris', 'Dana Wick', 'Eli Thorne'];
    expect(waiting(3, names)).toEqual([
      'info: 3 people are waiting for approval | Cleo Ferris, Dana Wick, Eli Thorne · the first has waited 1 hour',
    ]);
    expect(waiting(1204, names)).toEqual([
      'info: 1,204 people are waiting for approval | Cleo Ferris, Dana Wick, Eli Thorne and 1,201 more · the first has waited 1 hour',
    ]);
    // Whoever may not see the names is still told how long.
    expect(waiting(3, [])).toEqual([
      'info: 3 people are waiting for approval | The first has waited 1 hour',
    ]);
  });

  it('says where the failed turns ran, by the name the console has for the server', () => {
    const failed = (count: number, on: number, read: Partial<AttentionReads> = {}) =>
      said({
        overview: quietOverview({
          failed_turns: {
            ...quietOverview().failed_turns,
            count,
            most_on: on ? { host: 'maple-host', name: 'node-7', count: on } : null,
          },
        }),
        ...read,
      })[0];
    expect(failed(1, 0)).toBe('error: 1 turn failed in the last 24 hours');
    expect(failed(1, 1)).toBe('error: 1 turn failed in the last 24 hours | On node-7');
    expect(failed(4, 1)).toBe('error: 4 turns failed in the last 24 hours');
    expect(failed(4, 2)).toBe('error: 4 turns failed in the last 24 hours | 2 of them on node-7');
    expect(failed(4, 4, { servers: servers([allocation('maple')]) })).toBe(
      'error: 4 turns failed in the last 24 hours | All on maple',
    );
  });
});

describe('servers that need attention', () => {
  it('says how long one has not answered, on the clock that recorded it', () => {
    const down = servers([
      allocation('maple'),
      { status: 'offline', last_heartbeat_at: iso(NOW - 42 * MINUTE) },
    ]);
    expect(said({ servers: down })).toEqual([
      'error: Server maple is offline | No answer for 42 minutes',
    ]);
  });

  it('leaves out what an administrator asked for or is on its way', () => {
    expect(
      said({
        servers: servers(
          [allocation('paused'), { status: 'draining' }],
          [allocation('updating'), { status: 'draining', drain_fence_active: true }],
          [allocation('removing'), { status: 'draining', removal_pending: true }],
          [allocation('new', { state: 'pending' }), null],
        ),
      }),
    ).toEqual([]);
  });

  it('has a line for each state that is not expected, and one for them all past three', () => {
    expect(
      said({
        servers: servers(
          [allocation('ash'), null],
          [allocation('elm', { state: 'failed' }), null],
          [allocation('oak'), { allows_new_groups: false }],
        ),
      }),
    ).toEqual([
      'error: Server elm has failed',
      'warning: Server ash is waiting for its agent',
      'warning: Server oak takes no new sandboxes',
    ]);
    const down = ['ash', 'elm', 'fir', 'oak', 'yew'].map((name): [ComputeAllocation, Host] => [
      allocation(name),
      { status: 'offline' },
    ]);
    expect(said({ servers: servers(...down) })).toEqual([
      'error: 5 servers are offline | ash, elm, fir and 2 more',
    ]);
  });

  it('opens the page of a server that was added by hand', () => {
    const inventory: ComputeServerSnapshot = {
      allocations: [],
      hosts: [serverHost('lab-box', 'offline')],
      active_host: null,
      observed_at: iso(NOW),
    };
    const pool = runnerPool({ hosts: [runnerHost({ host: 'lab-box', status: 'offline' })] });
    const [item] = attentionItems(
      { ...UNREAD, servers: overviewServers(inventory, { pool, readAtMs: 0 }) },
      NOW,
    );
    expect(item.href).toBe('/admin/servers/lab-box');
  });
});

describe('server operations that need attention', () => {
  const two = servers([allocation('elm')], [allocation('oak')]);

  it('names what stopped, what may not have finished and what stands still', () => {
    expect(
      said({
        servers: two,
        operations: [
          serverOperation('elm', 'upgrade', { state: 'failed', message: 'No route to host.' }),
          serverOperation('oak', 'retire', { state: 'unknown' }),
          serverOperation('oak', 'rotate', {
            state: 'waiting',
            updated_at: iso(NOW - 7 * HOUR),
            message: 'Waiting for a node.',
          }),
          serverOperation('elm', 'import', { state: 'running', updated_at: iso(NOW - HOUR) }),
        ],
      }),
    ).toEqual([
      'error: Updating elm stopped | No route to host.',
      'warning: Releasing oak may not have finished',
      'warning: Replacing oak has not moved for 7 hours | Waiting for a node.',
    ]);
  });

  it('goes by the newest of a kind, and forgets what a later replacement made up for', () => {
    expect(
      said({
        servers: two,
        operations: [
          serverOperation('elm', 'inspect'),
          serverOperation('elm', 'inspect', { state: 'failed' }),
          serverOperation('oak', 'rotate'),
          serverOperation('oak', 'upgrade', { state: 'failed' }),
          serverOperation('gone', 'acquire', { state: 'failed' }),
        ],
      }),
    ).toEqual([]);
  });

  it('says once why a server has not come up, and once that it is offline', () => {
    expect(
      said({
        servers: servers([allocation('ash'), null], [allocation('elm'), { status: 'offline' }]),
        operations: [
          serverOperation('ash', 'acquire', { state: 'blocked', message: 'Docker is missing.' }),
          serverOperation('elm', 'inspect', { state: 'failed', message: 'Timed out.' }),
        ],
      }),
    ).toEqual(['error: Server elm is offline', 'error: Adding ash stopped | Docker is missing.']);
  });

  it('says the same of a creation that stopped so long ago that no list of operations has it', () => {
    const ash = neverCame('ash');
    const line = ['error: Adding ash stopped | No free node.'];
    const reads = { servers: servers([ash, null]) };
    expect(said({ ...reads, operations: [] })).toEqual(line);
    const listed = serverOperation('ash', 'acquire', { state: 'failed', message: 'No free node.' });
    expect(said({ ...reads, operations: [listed] })).toEqual(line);
    // Its host is up, so somebody finished it by hand.
    expect(said({ servers: servers([{ ...ash, state: 'ready' }]), operations: [] })).toEqual([]);
  });
});

describe('auto-scaling that waits for an administrator', () => {
  const failed_servers = { count: 3, reason: 'No SSH host keys.' };
  const stopped = (blocker_code: string, last_decision = {}, ...members: string[]) => ({
    ...autoscalingPool({}, { blocker_code, last_decision }),
    members: members.map((id) => autoscalingMember(id, 'blocked')),
  });

  it('has a line for each reason, also while nothing else is read', () => {
    expect(said({ pool: stopped('failed_servers', { failed_servers }) })).toEqual([
      'warning: Auto-scaling is stopped: 3 servers failed | No SSH host keys.',
    ]);
    expect(said({ pool: stopped('acquire_blocked') })).toEqual([
      'warning: Auto-scaling is stopped: needs a decision',
    ]);
    expect(said({ pool: stopped('placement_pinned') })).toEqual([
      'warning: Auto-scaling is stopped: one server is chosen',
    ]);
  });

  it('has none while it runs, is off or was refused a step', () => {
    for (const pool of [
      autoscalingPool(),
      autoscalingPool({}, { last_decision: { action: 'hold', code: 'at_maximum' } }),
      autoscalingPool({}, { blocker_code: 'autoscaling_at_capacity' }),
      autoscalingPool({ enabled: false }, stopped('failed_servers', { failed_servers }).runtime),
    ])
      expect(said({ pool })).toEqual([]);
  });

  it('says while the controller does not look, beside what it stopped for', () => {
    // The time of the server, a quarter of an hour behind the browser's.
    const answered = NOW - 15 * MINUTE;
    const seen = (observed_at: string | null, over = {}) => ({
      ...autoscalingPool({}, { observed_at, ...over }),
      observed_at: iso(answered),
    });
    const away = 'error: Auto-scaling is not working: last looked 12 minutes ago';
    const last = iso(answered - 12 * MINUTE);
    expect(said({ pool: seen(last) })).toEqual([away]);
    // An answer that is shown again later does not make it worse.
    expect(attentionItems({ ...UNREAD, pool: seen(last) }, NOW + DAY)[0].text).toBe(
      'Auto-scaling is not working: last looked 12 minutes ago',
    );
    expect(said({ pool: seen(null) })).toEqual([
      'error: Auto-scaling is not working: has not looked yet',
    ]);
    // The drawer says both too.
    expect(said({ pool: seen(last, { blocker_code: 'acquire_blocked' }) })).toEqual([
      away,
      'warning: Auto-scaling is stopped: needs a decision',
    ]);
    expect(said({ pool: seen(iso(answered - MINUTE)) })).toEqual([]);
    const { policy } = autoscalingPool({ enabled: false });
    expect(said({ pool: { ...seen(last), policy } })).toEqual([]);
  });

  it('says in its own line what became of the servers that stopped it', () => {
    const over = { state: 'blocked', message: 'Docker is missing.' } as const;
    const inventory = servers(
      [allocation('ash'), null],
      [allocation('elm'), null],
      [allocation('oak')],
    );
    const operations = [
      serverOperation('ash', 'acquire', over),
      // Another matter, and a server that the pool did not add.
      serverOperation('oak', 'upgrade', over),
      serverOperation('elm', 'acquire', over),
    ];
    const read = { servers: inventory, operations };
    expect(said({ ...read, pool: stopped('acquire_blocked', {}, 'ash', 'oak') })).toEqual([
      'error: Adding elm stopped | Docker is missing.',
      'error: Updating oak stopped | Docker is missing.',
      'warning: Auto-scaling is stopped: needs a decision | Adding ash stopped: Docker is missing.',
    ]);
    expect(said({ ...read, pool: stopped('acquire_blocked', {}, 'ash', 'elm') })).toEqual([
      'error: Updating oak stopped | Docker is missing.',
      'warning: Auto-scaling is stopped: needs a decision | Adding ash stopped, Adding elm stopped',
    ]);
    const why = stopped('failed_servers', { failed_servers }, 'ash', 'elm');
    expect(said({ ...read, pool: why })).toEqual([
      'error: Updating oak stopped | Docker is missing.',
      'warning: Auto-scaling is stopped: 3 servers failed | Adding 2 servers stopped. The last: No SSH host keys.',
    ]);
    // With its own reason, which may be another one than the last server's.
    const ash = { servers: servers([allocation('ash'), null]), operations: operations.slice(0, 1) };
    expect(said({ ...ash, pool: stopped('failed_servers', { failed_servers }, 'ash') })).toEqual([
      'warning: Auto-scaling is stopped: 3 servers failed | Adding ash stopped: Docker is missing.',
    ]);
    // The server tells it where the list of operations does not have it.
    const told = { servers: servers([neverCame('ash'), null]), operations: [] };
    expect(said({ ...told, pool: stopped('acquire_blocked', {}, 'ash') })).toEqual([
      'warning: Auto-scaling is stopped: needs a decision | Adding ash stopped: No free node.',
    ]);
    // It runs, so the servers have their own lines.
    const runs = { ...why, runtime: autoscalingPool().runtime };
    expect(said({ ...read, pool: runs })).toHaveLength(3);
  });
});

describe('auto-scaling that waits for an administrator', () => {
  const failed_servers = { count: 3, reason: 'No SSH host keys.' };
  const stopped = (blocker_code: string, last_decision = {}, ...members: string[]) => ({
    ...autoscalingPool({}, { blocker_code, last_decision }),
    members: members.map((id) => autoscalingMember(id, 'blocked')),
  });

  it('has a line for each reason, also while nothing else is read', () => {
    expect(said({ pool: stopped('failed_servers', { failed_servers }) })).toEqual([
      'warning: Auto-scaling is stopped: 3 servers failed | No SSH host keys.',
    ]);
    expect(said({ pool: stopped('acquire_blocked') })).toEqual([
      'warning: Auto-scaling is stopped: needs a decision',
    ]);
    expect(said({ pool: stopped('placement_pinned') })).toEqual([
      'warning: Auto-scaling is stopped: one server is chosen',
    ]);
  });

  it('has none while it runs, is off or was refused a step', () => {
    for (const pool of [
      autoscalingPool(),
      autoscalingPool({}, { last_decision: { action: 'hold', code: 'at_maximum' } }),
      autoscalingPool({}, { blocker_code: 'autoscaling_at_capacity' }),
      autoscalingPool({ enabled: false }, stopped('failed_servers', { failed_servers }).runtime),
    ])
      expect(said({ pool })).toEqual([]);
  });

  it('says while the controller does not look, beside what it stopped for', () => {
    // The time of the server, a quarter of an hour behind the browser's.
    const answered = NOW - 15 * MINUTE;
    const seen = (observed_at: string | null, over = {}) => ({
      ...autoscalingPool({}, { observed_at, ...over }),
      observed_at: iso(answered),
    });
    const away = 'error: Auto-scaling is not working: last looked 12 minutes ago';
    const last = iso(answered - 12 * MINUTE);
    expect(said({ pool: seen(last) })).toEqual([away]);
    // An answer that is shown again later does not make it worse.
    expect(attentionItems({ ...UNREAD, pool: seen(last) }, NOW + DAY)[0].text).toBe(
      'Auto-scaling is not working: last looked 12 minutes ago',
    );
    expect(said({ pool: seen(null) })).toEqual([
      'error: Auto-scaling is not working: has not looked yet',
    ]);
    // The drawer says both too.
    expect(said({ pool: seen(last, { blocker_code: 'acquire_blocked' }) })).toEqual([
      away,
      'warning: Auto-scaling is stopped: needs a decision',
    ]);
    expect(said({ pool: seen(iso(answered - MINUTE)) })).toEqual([]);
    const { policy } = autoscalingPool({ enabled: false });
    expect(said({ pool: { ...seen(last), policy } })).toEqual([]);
  });

  it('says in its own line what became of the servers that stopped it', () => {
    const over = { state: 'blocked', message: 'Docker is missing.' } as const;
    const inventory = servers(
      [allocation('ash'), null],
      [allocation('elm'), null],
      [allocation('oak')],
    );
    const operations = [
      serverOperation('ash', 'acquire', over),
      // Another matter, and a server that the pool did not add.
      serverOperation('oak', 'upgrade', over),
      serverOperation('elm', 'acquire', over),
    ];
    const read = { servers: inventory, operations };
    expect(said({ ...read, pool: stopped('acquire_blocked', {}, 'ash', 'oak') })).toEqual([
      'error: Adding elm stopped | Docker is missing.',
      'error: Updating oak stopped | Docker is missing.',
      'warning: Auto-scaling is stopped: needs a decision | Adding ash stopped: Docker is missing.',
    ]);
    expect(said({ ...read, pool: stopped('acquire_blocked', {}, 'ash', 'elm') })).toEqual([
      'error: Updating oak stopped | Docker is missing.',
      'warning: Auto-scaling is stopped: needs a decision | Adding ash stopped, Adding elm stopped',
    ]);
    const why = stopped('failed_servers', { failed_servers }, 'ash', 'elm');
    expect(said({ ...read, pool: why })).toEqual([
      'error: Updating oak stopped | Docker is missing.',
      'warning: Auto-scaling is stopped: 3 servers failed | Adding 2 servers stopped. The last: No SSH host keys.',
    ]);
    // With its own reason, which may be another one than the last server's.
    const ash = { servers: servers([allocation('ash'), null]), operations: operations.slice(0, 1) };
    expect(said({ ...ash, pool: stopped('failed_servers', { failed_servers }, 'ash') })).toEqual([
      'warning: Auto-scaling is stopped: 3 servers failed | Adding ash stopped: Docker is missing.',
    ]);
    // It runs, so the servers have their own lines.
    const runs = { ...why, runtime: autoscalingPool().runtime };
    expect(said({ ...read, pool: runs })).toHaveLength(3);
  });
});

describe('leases that need attention', () => {
  const ends = NOW + 2 * DAY + HOUR;
  const elm = (over: Partial<ComputeAllocation> = {}) =>
    servers([allocation('elm', { expires_at: iso(ends), ...over })]);
  const automatic = {
    management_mode: 'manage',
    policy: renewalPolicy({ enabled: true }),
  } as const;
  const refusal = (end: number, over = {}) =>
    serverOperation('elm', 'extend', {
      state: 'failed',
      request_id: `renew:elm:${end / 1000}:3`,
      ...over,
    });

  it('has one line for a lease that nothing renews, within three days of its end', () => {
    expect(said({ servers: elm() })).toEqual([
      'warning: Lease of elm ends in 2 days | Not renewed automatically',
    ]);
    expect(said({ servers: elm({ expires_at: iso(NOW + 4 * DAY) }) })).toEqual([]);
    expect(said({ servers: elm({ expires_at: iso(NOW + 5 * HOUR) }) })).toEqual([
      'error: Lease of elm ends in 5 hours | Not renewed automatically',
    ]);
    expect(said({ servers: elm({ expires_at: iso(NOW - MINUTE) }) })).toEqual([
      'error: Lease of elm has ended | Not renewed automatically',
    ]);
  });

  it('has none for one that is renewed by itself, or whose server is being released', () => {
    expect(said({ servers: elm(automatic) })).toEqual([]);
    expect(said({ servers: elm({ desired_state: 'absent' }) })).toEqual([]);
  });

  it('says once that the renewal was refused, however long the lease still has', () => {
    const refused = ['warning: Lease of elm ends in 2 days | Renewal was refused'];
    expect(said({ servers: elm(automatic), operations: [refusal(ends)] })).toEqual(refused);
    const asked = refusal(ends, { request_id: 'asked-by-hand', state: 'blocked' });
    expect(said({ servers: elm(), operations: [asked] })).toEqual(refused);
  });

  it('says why a lease that is to renew itself does not', () => {
    const reason = { code: 'credential_rejected', message: 'Save a working one.' };
    expect(said({ servers: elm({ ...automatic, blocked_reasons: [reason] }) })).toEqual([
      'warning: Lease of elm ends in 2 days | Not renewed while the provider refuses its account',
    ]);
    expect(said({ servers: elm({ ...automatic, expiration_known: false }) })).toEqual([
      'warning: Lease of elm ends in 2 days | Not renewed until the provider confirms the end',
    ]);
  });

  it('says that a renewal may not have finished', () => {
    const asked = refusal(ends, { state: 'unknown', message: 'The provider did not answer.' });
    expect(said({ servers: elm(automatic), operations: [asked] })).toEqual([
      'warning: Renewing the lease of elm may not have finished | The provider did not answer.',
    ]);
  });

  it('says nothing of a last renewal that is over, however it ended', () => {
    const long = { request_id: 'by-hand', created_at: iso(NOW - 40 * DAY) };
    const far = servers([allocation('elm', { ...automatic, expires_at: iso(NOW + 9 * DAY) })]);
    for (const state of ['succeeded', 'cancelled'] as const)
      expect(
        said({ servers: far, operations: [serverOperation('elm', 'extend', { ...long, state })] }),
      ).toEqual([]);
    const refused = serverOperation('elm', 'extend', { ...long, state: 'blocked' });
    const updated = serverOperation('elm', 'upgrade', {
      created_at: iso(NOW - 30 * DAY),
    });
    expect(said({ servers: far, operations: [refused] })).toHaveLength(1);
    expect(said({ servers: far, operations: [updated, refused] })).toEqual([]);
  });

  it('forgets a refusal once the lease was renewed after it', () => {
    expect(said({ servers: elm(automatic), operations: [refusal(ends - DAY)] })).toEqual([]);
    expect(
      said({
        servers: elm(automatic),
        operations: [serverOperation('elm', 'extend'), refusal(ends)],
      }),
    ).toEqual([]);
  });
});

describe('settings, checks and the audit log', () => {
  it('has a line for each failed check, and leaves other warnings to Security', () => {
    const items = attentionItems(
      {
        ...UNREAD,
        security: securityChecks(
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
          {
            id: 'weak_credentials',
            status: 'failed',
            credentials: ['ADMIN_TOKEN'],
            minimum_bytes: 32,
          },
        ),
      },
      NOW,
    );
    expect(items.map(({ text, action, href, external }) => [text, action, href, external])).toEqual(
      [
        [
          'Security check failed: Captcha',
          'Set up',
          '/admin/settings#accounts.turnstile_secret_key',
          undefined,
        ],
        [
          'Security check failed: Credential length',
          'Open',
          'https://doc.agent.hybridinference.org/configuration.html#own-secrets',
          true,
        ],
      ],
    );
  });

  it('says what is not set up, but not what stops every turn a second time', () => {
    const groups = [
      {
        key: 'execution',
        label: 'Agent execution',
        required: true,
        configured: false,
        needs_setup: true,
        missing: [{ key: 'control_signing_secret', label: 'Signing key' }],
      },
      {
        key: 'github',
        label: 'GitHub account connections',
        required: false,
        configured: false,
        needs_setup: true,
        missing: [
          { key: 'github_app_id', label: 'App ID' },
          { key: 'github_app_private_key', label: 'Private key' },
        ],
      },
      {
        key: 'gitlab',
        label: 'GitLab',
        required: false,
        configured: false,
        needs_setup: false,
        missing: [],
      },
    ];
    const github =
      'warning: Not set up: GitHub account connections | Missing: App ID and Private key';
    expect(said({ settings: settings({ groups }) })).toEqual([
      'warning: Not set up: Agent execution | Missing: Signing key',
      github,
    ]);
    const [alarm, ...rest] = said({
      queue: queue('execution_unconfigured'),
      settings: settings({ groups }),
    });
    expect(alarm).toMatch(/^error: Turns are not starting \| No turn can start: the server/);
    expect(rest).toEqual([github]);
    expect(
      said({ settings: settings({ bootstrap_missing: [{ key: 'K', label: 'Root key' }] }) }),
    ).toEqual(['warning: Not set up: Root key']);
  });

  it('does not claim that turns stand still when the queue could not be read', () => {
    expect(said({ queue: queue('queue_health_unavailable') })[0]).toMatch(
      /^error: It is not known whether turns are starting/,
    );
    expect(said({ queue: queue('queued_for_server_update') })[0]).toMatch(
      /^error: Some turns are not starting/,
    );
    expect(said({ queue: queue('queued_for_removed_host') })[0]).toMatch(
      /^error: Some turns are not starting/,
    );
  });

  it('names each sandbox whose deletion has not finished, and opens it', () => {
    const open = (...hours: number[]) => ({
      count: hours.length,
      oldest: hours
        .slice(0, 3)
        .map((ago, at) => ({ sandbox_id: `asbx_${at}`, requested_at: iso(NOW - ago * HOUR) })),
    });
    const items = (...hours: number[]) =>
      attentionItems(
        { ...UNREAD, overview: quietOverview({ unfinished_deletions: open(...hours) }) },
        NOW,
      ).map(({ tone, text, detail, href }) => [tone, text, detail, href]);
    const text = 'A sandbox deletion has not finished';
    expect(items(240, 9)).toEqual([
      ['warning', text, 'asbx_0 · requested 10 days ago', '/admin/sandboxes/asbx_0'],
      ['warning', text, 'asbx_1 · requested 9 hours ago', '/admin/sandboxes/asbx_1'],
    ]);
    // Past three the oldest keep their lines, and the rest are counted below them.
    expect(items(240, 9, 8, 7)).toEqual([
      ...items(240, 9, 8),
      ['warning', '1 more sandbox deletion has not finished', undefined, undefined],
    ]);
    expect(items(240, 9, 8, 7, 7).map(([, line]) => line)).toEqual([
      text,
      text,
      text,
      '2 more sandbox deletions have not finished',
    ]);
  });
});
