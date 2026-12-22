import { type Page } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

// A ULID-shaped account ID, kept out of a `key:` line so that secret scanning does not read it as
// an API key.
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

const securityChecks = {
  generated_at: iso(now),
  checks: [
    {
      id: 'signup',
      status: 'failed',
      signup_open: true,
      approval: 'domains',
      signup_domains: 0,
      provider_approves: true,
    },
    {
      id: 'captcha',
      status: 'failed',
      signup_open: true,
      configured: false,
      site_key_set: false,
    },
    { id: 'alert_webhook', status: 'warning', setting: 'alert_webhook_url', configured: false },
    { id: 'status_page', status: 'warning', setting: 'site.status_url', configured: false },
    {
      id: 'admin_token_use',
      status: 'warning',
      token_set: true,
      actions: 3,
      latest_at: iso(now - 2 * HOUR),
      since: iso(now - 7 * 24 * HOUR),
    },
    { id: 'weak_credentials', status: 'passed', credentials: [], minimum_bytes: 32 },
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

const topUsers = {
  since: iso(now - 7 * 24 * 3_600_000),
  until: iso(now),
  generated_at: iso(now),
  summary: aggregate(15),
  by_user: byUser,
};

async function asAdministrator(page: Page) {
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
  await page.route('**/api/admin/agent/overview/security-checks', (route) =>
    route.fulfill({ json: securityChecks }),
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
  'Security checklist',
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

test.beforeEach(async ({ page }) => {
  await asAdministrator(page);
});
test.afterEach(noUnknownCalls);

test.describe('beside the task list at 1,100px', () => {
  test.use({ viewport: { width: 1100, height: 760 } });

  test("the account menu's Admin item opens the Overview", async ({ page }) => {
    await page.goto('/admin/usage');
    await page.getByRole('button', { name: /^Account menu/ }).click();
    await page
      .getByRole('menu', { name: 'Account menu' })
      .getByRole('menuitem', { name: 'Admin', exact: true })
      .click();
    await expect(page).toHaveURL(/\/admin$/);
    await expect(page).toHaveTitle(/^Overview · Admin/);
    const sections = page.getByRole('navigation', { name: 'Admin sections' });
    await expect(sections.getByRole('link', { name: 'Overview' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(await sections.evaluate((strip) => strip.scrollWidth - strip.clientWidth)).toBe(0);
  });

  test('the areas sit two to a row, and the checklist and sensitive actions take the whole width', async ({
    page,
  }) => {
    await page.goto('/admin');
    const [pending, failed, serverCard, users, checklist, actions] = await boxes(page);
    expect(failed.y).toBe(pending.y);
    expect(users.y).toBe(serverCard.y);
    expect(serverCard.y).toBeGreaterThan(pending.y);
    expect(checklist.y).toBeGreaterThan(serverCard.y);
    expect(actions.y).toBeGreaterThan(checklist.y);
    const row = Math.round(users.x + users.width - serverCard.x);
    expect(Math.round(checklist.width)).toBe(row);
    expect(Math.round(actions.width)).toBe(row);
    expect(await spill(page)).toBe(0);
  });

  test('the headline figures fill two rows of three, each row in line with the page', async ({
    page,
  }) => {
    await page.goto('/admin');
    await expect(page.getByRole('link', { name: 'Security checks passed: 1 of 6' })).toBeVisible();
    const left = (await page.getByRole('heading', { level: 1 }).boundingBox())!.x;
    const labels = await page.locator('dl[aria-label="Headline figures"] dt').evaluateAll((terms) =>
      terms.map((term) => ({
        x: term.getBoundingClientRect().x,
        y: term.getBoundingClientRect().y,
      })),
    );
    expect(labels).toHaveLength(6);
    const rows = [labels.slice(0, 3), labels.slice(3)];
    for (const row of rows) {
      expect(new Set(row.map(({ y }) => y)).size).toBe(1);
      expect(row[0].x).toBeCloseTo(left, 1);
    }
    expect(rows[1][0].y).toBeGreaterThan(rows[0][0].y);
  });

  test("a status's words share a baseline with the text beside them", async ({ page }) => {
    await page.goto('/admin');
    const rows = [
      page.getByRole('region', { name: 'Needs attention' }).getByRole('listitem'),
      page.getByRole('list', { name: 'Security checks' }).getByRole('listitem'),
    ];
    for (const row of rows) {
      await expect(row.first()).toBeVisible();
      for (const item of await row.all()) {
        // Every piece is 14px on a 20px line, so equal tops are equal baselines.
        const tops = await item.evaluate((element) => {
          const words = element.querySelector('[aria-hidden="true"]')!.nextSibling!;
          return [words, element.querySelector('a, p')!].map((node) => {
            const range = document.createRange();
            range.selectNodeContents(node);
            return range.getClientRects()[0].top;
          });
        });
        expect(Math.abs(tops[0] - tops[1])).toBeLessThan(0.5);
      }
    }
  });

  test("each check's status, line and link sit on one row", async ({ page }) => {
    await page.goto('/admin');
    const checks = page
      .getByRole('region', { name: 'Security checklist' })
      .getByRole('list', { name: 'Security checks' })
      .getByRole('listitem');
    await expect(checks).toHaveCount(6);
    for (const check of await checks.all()) {
      const [status, , line, link] = await check
        .locator(':scope > *')
        .evaluateAll((cells) => cells.map((cell) => cell.getBoundingClientRect().top));
      // Baseline-aligned in one grid row: the tops differ by a few pixels at most.
      expect(Math.abs(line - status)).toBeLessThan(6);
      expect(Math.abs(link - status)).toBeLessThan(6);
    }
    const [approval, provider] = await checks.first().getByRole('link').all();
    await expect(approval).toHaveText('Approval settings');
    await expect(provider).toHaveText('Provider approval setting');
    const [first, second] = [(await approval.boundingBox())!, (await provider.boundingBox())!];
    expect(second.x).toBe(first.x);
    expect(second.y).toBeGreaterThanOrEqual(first.y + first.height);
  });

  for (const { missing, field, captcha, secretSaved } of [
    {
      missing: 'the secret key',
      field: 'accounts.turnstile_secret_key',
      captcha: { status: 'failed', configured: false, site_key_set: false },
      secretSaved: false,
    },
    {
      missing: 'only the site key',
      field: 'accounts.turnstile_site_key',
      captcha: { status: 'passed', configured: true, site_key_set: false },
      secretSaved: true,
    },
  ]) {
    test(`with ${missing} empty, the captcha check opens that field, focused`, async ({ page }) => {
      await captchaSettings(page, secretSaved);
      await page.route('**/api/admin/agent/overview/security-checks', (route) =>
        route.fulfill({
          json: {
            ...securityChecks,
            checks: securityChecks.checks.map((check) =>
              check.id === 'captcha' ? { ...check, ...captcha } : check,
            ),
          },
        }),
      );
      await page.goto('/admin');
      await page
        .getByRole('region', { name: 'Security checklist' })
        .getByRole('link', { name: 'Captcha settings' })
        .click();
      await expect(page).toHaveURL(
        new RegExp(
          `/admin/settings\\?tab=accounts#application-setting-${field.replaceAll('.', '\\.')}$`,
        ),
      );
      await expect(page.locator(`[id="application-setting-${field}"]`)).toBeFocused();
    });
  }
});

async function captchaSettings(page: Page, secretSaved: boolean) {
  await page.route('**/api/admin/agent/settings', (route) =>
    route.fulfill({
      json: {
        revision: 1,
        definitions: [
          {
            key: 'accounts.turnstile_site_key',
            category: 'Accounts',
            label: 'Turnstile site key',
            kind: 'string',
            default: '',
            secret: false,
            description: 'Public; shown to the sign-up and phone-code forms.',
          },
          {
            key: 'accounts.turnstile_secret_key',
            category: 'Accounts',
            label: 'Turnstile secret key',
            kind: 'string',
            default: '',
            secret: true,
            description: 'When empty, captcha is not checked.',
          },
        ],
        values: { 'accounts.turnstile_site_key': '', 'accounts.turnstile_secret_key': null },
        secret_configured: { 'accounts.turnstile_secret_key': secretSaved },
        setup: { required: false, groups: [], bootstrap_missing: [] },
      },
    }),
  );
  await page.route('**/api/admin/agent/sandbox-archive-settings', (route) =>
    route.fulfill({ json: null }),
  );
}

test.describe('on a phone', () => {
  test.use({ viewport: { width: 404, height: 760 } });

  test('the areas are one to a row, none spilling sideways', async ({ page }) => {
    await page.goto('/admin');
    const found = await boxes(page);
    for (const [index, box] of found.entries()) {
      expect(box.x).toBe(found[0].x);
      if (index > 0) expect(box.y).toBeGreaterThan(found[index - 1].y);
    }
    expect(await spill(page)).toBe(0);
  });
});
