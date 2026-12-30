import { type Page } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

const OWNER = { account_id: '01KQGM0E6VEG598F', label: 'grace@example.test', deleted: false };
// Built here, so that no committed file holds a string of a real token's shape.
const SECRET = ['caat1', 'BrowserFixture'.padEnd(43, '0')].join('.');

function token(over: Record<string, unknown> = {}) {
  return {
    id: 'atk_01',
    name: 'deploy-bot',
    purpose: 'Holds the host fence while a deployment replaces the control plane.',
    scope: 'deploy',
    owner: OWNER,
    created_at: '2026-12-01T12:00:00Z',
    created_by: `admin:${OWNER.account_id}`,
    expires_at: '2027-03-01T12:00:00Z',
    revoked_at: null,
    revoked_by: null,
    last_used_at: '2026-12-21T08:00:00Z',
    last_used_ip: '203.0.113.9',
    state: 'active',
    ...over,
  };
}

const TOKENS = [
  token(),
  token({
    id: 'atk_02',
    name: 'pool-monitor',
    purpose: 'Reads the server pool for the lab dashboard.',
    scope: 'read',
    expires_at: '2026-12-15T12:00:00Z',
    last_used_at: null,
    last_used_ip: null,
    state: 'expired',
  }),
  token({
    id: 'atk_03',
    name: 'nightly-servers',
    purpose: 'Replaced by deploy-bot.',
    scope: 'servers',
    revoked_at: '2026-12-10T09:00:00Z',
    revoked_by: `admin:${OWNER.account_id}`,
    state: 'revoked',
  }),
  token({
    id: 'atk_05',
    name: 'fence-before-rotation',
    purpose: 'Held the host fence before the session secret was rotated.',
    state: 'key_rotated',
  }),
];

const OWNER_ACCOUNT = {
  id: OWNER.account_id,
  email: OWNER.label,
  email_verified: true,
  status: 'active',
  is_admin: true,
  admin_by_setting: false,
  waitlist: {
    status: 'approved',
    purpose: '',
    review_reason: null,
    version: 1,
    submitted_at: null,
    reviewed_at: null,
  },
  created_at: '2026-11-01T00:00:00Z',
  identity: {
    locale: null,
    email: OWNER.label,
    email_verified: true,
    login_name: null,
    phone: null,
    has_password: true,
    identity_verified: true,
    user_name: 'Grace Example',
    label: OWNER.label,
  },
};

function auditEntry(id: number, over: Record<string, unknown>) {
  return {
    id,
    action: 'agent.runner_host.drain',
    category: 'servers',
    kind: 'change',
    actor_id: 'admin:browser-owner',
    actor_type: 'admin',
    actor_account_id: 'browser-owner',
    actor_label: 'browser-owner@example.test',
    actor_deleted: false,
    actor_token: null,
    admin_ip: '203.0.113.9',
    target_user_id: null,
    subject_label: null,
    subject_deleted: false,
    target_type: 'host',
    target_id: 'gpu-node-a',
    target_label: null,
    details: { host: 'gpu-node-a' },
    success: true,
    outcome: 'applied',
    result: null,
    result_at: null,
    reason: null,
    created_at: '2026-12-21T08:00:00Z',
    ...over,
  };
}

const ENTRIES = [
  auditEntry(3, {
    actor_id: 'token:atk_01',
    actor_type: 'named_token',
    actor_account_id: null,
    actor_label: OWNER.label,
    actor_token: { id: 'atk_01', name: 'deploy-bot', owner_account_id: OWNER.account_id },
  }),
  auditEntry(2, {
    action: 'agent.admin_token.shared_use',
    category: 'admin_access',
    kind: 'access',
    actor_id: 'admin-token',
    actor_type: 'break_glass',
    actor_account_id: null,
    actor_label: null,
    target_type: 'admin_token',
    target_id: 'shared',
    details: { method: 'GET', route: '/admin/agent/runner-hosts', window_s: 3600 },
  }),
  auditEntry(1, {
    action: 'agent.admin_token.create',
    category: 'admin_access',
    target_type: 'admin_token',
    target_id: 'atk_01',
    target_user_id: OWNER.account_id,
    subject_label: OWNER.label,
    details: { token_id: 'atk_01', name: 'deploy-bot', scope: 'deploy' },
  }),
];

test.beforeEach(async ({ page }) => {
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
  await page.route('**/api/admin/agent/overview/security-checks', (route) =>
    route.fulfill({ json: { generated_at: '2026-12-21T08:00:00Z', checks: [] } }),
  );
  await page.route('**/api/v1/admin/accounts?*', (route) =>
    route.fulfill({ json: { accounts: [OWNER_ACCOUNT], total: 1, counts: {} } }),
  );
  await page.route('**/api/v1/admin/accounts/listed-administrators', (route) =>
    route.fulfill({ json: { accounts: [], without_account: 0 } }),
  );
  await page.route('**/api/admin/agent/audit-log?*', (route) =>
    route.fulfill({
      json: { entries: [], next_before: null, write_failures: { count: 0, latest_at: null } },
    }),
  );
  await page.route('**/api/admin/agent/sandbox-archive-settings', (route) =>
    route.fulfill({ json: null }),
  );
});

test.afterEach(noUnknownCalls);

async function fits(page: Page, selector: string) {
  return page
    .locator(selector)
    .first()
    .evaluate((element) => element.scrollWidth <= element.clientWidth);
}

async function noSidewaysScroll(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
}

for (const width of [1100, 404]) {
  test(`the tokens, their Create dialog and the secret shown once fit at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 760 });
    const created = token({ id: 'atk_04', name: 'server-rotation', scope: 'servers' });
    let tokens = TOKENS;
    await page.route('**/api/admin/agent/admin-tokens', async (route) => {
      if (route.request().method() === 'POST') {
        tokens = [created, ...TOKENS];
        await route.fulfill({ status: 201, json: { token: created, secret: SECRET } });
        return;
      }
      await route.fulfill({
        json: { tokens, default_expiry_days: 90, max_expiry_days: 365 },
      });
    });
    // Where the list was until it got a page.
    await page.goto('/admin/settings?tab=admin-tokens');
    await expect(page).toHaveURL(/\/admin\/security/);
    const table = page.getByRole('table', { name: 'Admin tokens' });
    const row = (name: string) =>
      table.getByRole('row').filter({ has: page.getByRole('button', { name, exact: true }) });
    await expect(row('deploy-bot')).toBeInViewport();
    await expect(row('nightly-servers')).toContainText('Revoked');
    await expect(row('fence-before-rotation')).toContainText('Ended');
    await noSidewaysScroll(page);
    await page.screenshot({ path: testInfo.outputPath('list.png') });

    await row('fence-before-rotation').getByRole('button').first().click();
    const details = page.getByRole('dialog', { name: 'fence-before-rotation' });
    await expect(details).toContainText('Ended: the session secret was rotated');
    await page.screenshot({ path: testInfo.outputPath('ended.png') });
    await details.getByRole('button', { name: 'Revoke' }).click();
    const revoke = page.getByRole('dialog', { name: 'Revoke fence-before-rotation?' });
    await expect(revoke).toContainText('Its requests are refused already.');
    await page.keyboard.press('Escape');
    await expect(revoke).toHaveCount(0);
    await expect(details).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(details).toHaveCount(0);

    await page.getByRole('button', { name: 'Create token' }).click();
    const create = page.getByRole('dialog', { name: 'Create admin token' });
    await create.getByLabel('Name').fill('server-rotation');
    await create.getByLabel('Purpose').fill('Replaces servers whose lease ends.');
    await create.getByRole('radio', { name: /^Servers/ }).check();
    await expect(create.getByLabel('Expires after')).toHaveText('90 days');
    expect(await create.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(
      true,
    );
    await page.screenshot({ path: testInfo.outputPath('create.png') });

    await create.getByRole('button', { name: 'Create token' }).click();
    const secret = page.getByRole('dialog', { name: 'Copy server-rotation now' });
    await expect(secret.getByText(SECRET)).toBeVisible();
    expect(await fits(page, '[role="dialog"] code')).toBe(true);
    await expect(secret).toBeInViewport({ ratio: 1 });
    await page.screenshot({ path: testInfo.outputPath('secret.png') });
    await secret.getByRole('button', { name: 'Done' }).click();
    await expect(row('server-rotation')).toBeVisible();
  });

  test(`the Audit log names a token and its owner, and warns about the shared token at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 760 });
    await page.route('**/api/admin/agent/audit-log*', (route) =>
      route.fulfill({
        json: {
          entries: ENTRIES,
          next_before: null,
          write_failures: { count: 0, latest_at: null },
        },
      }),
    );
    await page.route('**/api/v1/admin/accounts/lookup?*', (route) =>
      route.fulfill({ json: { accounts: [OWNER_ACCOUNT] } }),
    );
    await page.goto('/admin/audit');
    const row = (text: string) => page.getByRole('row').filter({ hasText: text });
    const byToken = row('Paused new work on gpu-node-a');
    // The column goes on a phone, and a line under the row's name takes its place.
    const actor = (of: typeof byToken) =>
      width < 700 ? of.getByRole('rowheader') : of.getByRole('cell').first();
    await expect(actor(byToken)).toContainText('deploy-bot');
    await expect(actor(byToken)).toContainText('Admin token, owned by');
    const owner = { name: 'Grace Example grace@example.test' };
    await expect(actor(byToken).getByRole('link', owner)).toHaveAttribute(
      'href',
      `/admin/users/${OWNER.account_id}`,
    );
    const shared = row('Used the shared recovery token');
    await expect(actor(shared).getByText('No person attached')).toBeVisible();
    for (const cell of [actor(byToken), actor(shared)])
      expect(await cell.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(
        true,
      );
    await noSidewaysScroll(page);
    await page.screenshot({ path: testInfo.outputPath('audit.png'), fullPage: true });

    const drawer = page.getByRole('dialog');
    const facts = drawer.locator('dl');
    const wraps = () => facts.evaluate((element) => element.scrollWidth <= element.clientWidth);
    await byToken.getByRole('button', { name: /Paused new work/ }).click();
    await expect(facts.getByRole('link', owner)).toHaveAttribute(
      'href',
      `/admin/users/${OWNER.account_id}`,
    );
    expect(await wraps()).toBe(true);
    await page.keyboard.press('Escape');
    await expect(drawer).toBeHidden();
    await shared.getByRole('button', { name: /Used the shared recovery token/ }).click();
    await expect(facts).toContainText('No person attached');
    await expect(facts).toContainText('Anyone holding the deployment’s ADMIN_TOKEN');
    expect(await wraps()).toBe(true);
    await noSidewaysScroll(page);
    await page.screenshot({ path: testInfo.outputPath('audit-details.png'), fullPage: true });
  });
}
