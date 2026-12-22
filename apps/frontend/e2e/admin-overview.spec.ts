import { type Page } from '@playwright/test';
import { expect, test } from './network-change';

// The admin Overview in the production build: the header's Admin link opens
// it, and its cards sit two to a row beside the task list on a screen about
// 1,100px wide and one to a row on a phone, none spilling sideways.

// A ULID-shaped account ID, kept out of a `key:` line so secret scanning does not
// read it as an API key.
const TOP_USER_ID = '01JF8Z6Q3V0R5K7N2M4P6T8W9Y';

const now = Date.now();
const iso = (time: number) => new Date(time).toISOString();
const HOUR = 3_600_000;

function sensitive(id: number, action: string, label: string) {
  return {
    id,
    action,
    category: 'accounts',
    kind: 'change',
    actor_id: 'admin:browser-owner',
    actor_type: 'admin',
    actor_account_id: 'browser-owner',
    actor_label: 'Browser Owner',
    actor_deleted: false,
    actor_erased: false,
    admin_ip: '203.0.113.9',
    target_user_id: `acct-${id}`,
    subject_label: label,
    subject_deleted: false,
    subject_erased: false,
    target_type: 'account',
    target_id: `acct-${id}`,
    target_label: null,
    details: null,
    success: true,
    outcome: 'applied',
    result: null,
    result_at: null,
    reason: null,
    created_at: iso(now - id * HOUR),
  };
}

const overview = {
  generated_at: iso(now),
  pending_applications: { count: 3, oldest_submitted_at: iso(now - 10 * 24 * HOUR) },
  failed_turns: { count: 4, since: iso(now - 24 * HOUR), until: iso(now) },
  sensitive_events: [
    sensitive(
      1,
      'agent.local_account.suspend',
      'a-visiting-researcher-with-a-long-address@example.com',
    ),
    sensitive(2, 'agent.local_account.grant_admin', 'ada@example.com'),
  ],
};

const servers = {
  allocations: [
    {
      id: 'alloc-1',
      name: 'cloudlab-gpu-node-with-a-long-experiment-name',
      provider_id: 'cloudlab',
      state: 'ready',
      external_id: 'exp-1',
      expires_at: iso(now + 147 * HOUR),
      observed_at: iso(now),
      created_at: iso(now - 48 * HOUR),
      revision: 1,
      allowed_actions: [],
      blocked_reasons: [],
      nodes: [{ id: 'node-1', name: 'node-1', hosts: ['compute-a'] }],
      policy: {},
    },
  ],
  hosts: [
    {
      host: 'compute-a',
      compute_node_id: 'node-1',
      allocation_id: 'alloc-1',
      retained_groups: 1,
      status: 'online',
    },
    {
      host: 'lab-box',
      compute_node_id: null,
      allocation_id: null,
      retained_groups: 0,
      status: 'offline',
    },
  ],
  active_host: null,
  observed_at: iso(now),
};

function aggregate(runs: number) {
  return {
    run_count: runs,
    attempt_count: runs,
    totals: {
      calls: null,
      tokens_in: runs * 40_000,
      tokens_out: runs * 1_000,
      cache_read: null,
      cache_write: null,
      reasoning: null,
      spent_usd: null,
    },
    unknown_rows: null,
    estimated_calls: 0,
    oldest_queried_at: iso(now),
    runs_with_snapshot: runs,
    missing_attempts: 0,
    status_counts: { available: runs, partial: 0, pending: 0, unavailable: 0 },
    active_runs: 0,
    refreshing_runs: 0,
  };
}

const byUser = {
  group_count: 2,
  groups: [
    { key: 'a-very-long-account-identifier-for-a-visiting-researcher', usage: aggregate(9) },
    { key: TOP_USER_ID, usage: aggregate(6) },
  ],
  other: null,
};

/** What the Usage page reads, for the test that starts there. */
const usage = {
  schema_version: 2,
  source: 'runtime_reported',
  finalized: false,
  selection: {},
  generated_at: iso(now),
  summary: aggregate(15),
  days: [],
  by_user: byUser,
  by_model: { group_count: 0, groups: [], other: null },
};

/** What the Overview's top token users card reads. */
const topUsers = {
  since: iso(now - 7 * 24 * 3_600_000),
  until: iso(now),
  generated_at: iso(now),
  summary: aggregate(15),
  by_user: byUser,
};

async function asAdministrator(page: Page) {
  // Pages this spec opens only to leave read nothing it checks.
  await page.route('**/api/admin/**', (route) =>
    route.fulfill({ status: 503, json: { detail: 'Not part of this test' } }),
  );
  await page.route('**/api/v1/admin/**', (route) =>
    route.fulfill({ status: 503, json: { detail: 'Not part of this test' } }),
  );
  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({
      json: {
        id: 'browser-owner',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    }),
  );
  await page.route('**/api/admin/agent/settings', (route) =>
    route.fulfill({
      json: {
        revision: 1,
        definitions: [],
        values: {},
        secret_configured: {},
        setup: { required: false, groups: [], bootstrap_missing: [] },
      },
    }),
  );
  await page.route('**/api/admin/agent/overview', (route) => route.fulfill({ json: overview }));
  await page.route('**/api/admin/agent/overview/top-users', (route) =>
    route.fulfill({ json: topUsers }),
  );
  await page.route('**/api/admin/agent/servers', (route) => route.fulfill({ json: servers }));
  await page.route('**/api/admin/agent/runner-hosts', (route) =>
    route.fulfill({
      json: {
        hosts: [],
        active_host: null,
        execution_profile: 'untrusted-kata-v1',
        host_settings: {},
        host_setting_definitions: [],
        runtime_versions: {},
        observed_at: null,
      },
    }),
  );
  await page.route('**/api/admin/agent/usage?*', (route) => route.fulfill({ json: usage }));
}

const CARDS = [
  'Waiting for approval',
  'Failed turns',
  'Servers',
  'Top token users',
  'Sensitive actions',
];

async function boxes(page: Page) {
  const found = [];
  for (const name of CARDS) {
    const card = page.getByRole('region', { name });
    await expect(card).toBeVisible();
    found.push((await card.boundingBox())!);
  }
  return found;
}

/** How far a card's content runs past its own edge; 0 when nothing spills. */
async function spill(page: Page) {
  return page.evaluate(() =>
    Math.max(
      ...[...document.querySelectorAll('section[aria-labelledby]')].map(
        (card) => card.scrollWidth - card.clientWidth,
      ),
      document.scrollingElement!.scrollWidth - document.scrollingElement!.clientWidth,
    ),
  );
}

test.beforeEach(async ({ page, request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await asAdministrator(page);
});
test.afterEach(async ({ request }) => {
  const state = await (await request.get('/__fixture/state')).json();
  expect(state.unknown).toEqual([]);
});

test.describe('beside the task list at 1,100px', () => {
  test.use({ viewport: { width: 1100, height: 760 } });

  test("the header's Admin link opens the Overview", async ({ page }) => {
    await page.goto('/admin/usage');
    await page
      .getByRole('navigation', { name: 'Product navigation' })
      .getByRole('link', { name: 'Admin', exact: true })
      .click();
    await expect(page).toHaveURL(/\/admin$/);
    await expect(page).toHaveTitle(/^Overview · Admin/);
    const sections = page.getByRole('navigation', { name: 'Admin sections' });
    await expect(sections.getByRole('link', { name: 'Overview' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    // With the Overview added, every section still fits beside the task list.
    expect(await sections.evaluate((strip) => strip.scrollWidth - strip.clientWidth)).toBe(0);
  });

  test('the cards sit two to a row and the sensitive actions take the whole width', async ({
    page,
  }) => {
    await page.goto('/admin');
    const [pending, failed, serverCard, users, actions] = await boxes(page);
    expect(failed.y).toBe(pending.y);
    expect(users.y).toBe(serverCard.y);
    expect(serverCard.y).toBeGreaterThan(pending.y);
    expect(actions.y).toBeGreaterThan(serverCard.y);
    expect(Math.round(actions.width)).toBe(Math.round(users.x + users.width - serverCard.x));
    expect(await spill(page)).toBe(0);
  });
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 404, height: 760 } });

  test('the cards are one to a row, none spilling sideways', async ({ page }) => {
    await page.goto('/admin');
    const found = await boxes(page);
    for (const [index, box] of found.entries()) {
      expect(box.x).toBe(found[0].x);
      if (index > 0) expect(box.y).toBeGreaterThan(found[index - 1].y);
    }
    expect(await spill(page)).toBe(0);
  });
});
