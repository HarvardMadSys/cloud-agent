import { type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Admin → Settings → Admin tokens and the Audit log's token entries in the
// production build, wide and on a phone: the list, the Create dialog and the
// secret shown once fit the screen, and an entry by a named token shows its
// name and owner in full, where an entry by the shared recovery token warns
// that no person is attached.

const OWNER = { account_id: '01KQGM0E6VEG598F', label: 'grace@example.test', deleted: false };
// Built here, so no committed file holds a string of a real token's shape.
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

/** The owner as the account lookup answers, so the Audit log names it as every admin page does. */
const OWNER_ACCOUNT = {
  id: OWNER.account_id,
  email: OWNER.label,
  email_verified: true,
  status: 'active',
  is_admin: true,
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

test.beforeEach(async ({ page, request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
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
  await page.route('**/api/admin/agent/sandbox-archive-settings', (route) =>
    route.fulfill({ json: null }),
  );
});

test.afterEach(async ({ request }) => {
  const state = await (await request.get('/__fixture/state')).json();
  expect(state.unknown).toEqual([]);
});

/** Whether `selector`'s first match fits its own box, cutting nothing off. */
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
    await page.route('**/api/admin/agent/admin-tokens', async (route) => {
      if (route.request().method() === 'POST') {
        await route.fulfill({ status: 201, json: { token: created, secret: SECRET } });
        return;
      }
      await route.fulfill({
        json: { tokens: TOKENS, default_expiry_days: 90, max_expiry_days: 365 },
      });
    });
    await page.goto('/admin/settings?tab=admin-tokens');
    const panel = page.getByRole('tabpanel', { name: 'Admin tokens' });
    await expect(panel.getByRole('listitem', { name: 'deploy-bot' })).toBeVisible();
    await expect(panel.getByRole('listitem', { name: 'nightly-servers' })).toContainText('Revoked');
    const rotated = panel.getByRole('listitem', { name: 'fence-before-rotation' });
    await expect(rotated).toContainText('Ended: the session secret was rotated');
    await expect(rotated.getByRole('button')).toHaveText(['Revoke']);
    await noSidewaysScroll(page);
    await panel
      .getByRole('heading', { name: 'Tokens' })
      .evaluate((heading) => heading.scrollIntoView({ block: 'start' }));
    await page.screenshot({ path: testInfo.outputPath('list.png') });
    await rotated.evaluate((card) => card.scrollIntoView({ block: 'center' }));
    await page.screenshot({ path: testInfo.outputPath('ended.png') });

    await panel.getByRole('button', { name: 'Create token' }).click();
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
    await expect(panel.getByRole('listitem', { name: 'server-rotation' })).toBeVisible();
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
    // Each record is a row group of the log's table: its row, and its details.
    const rows = page.getByRole('rowgroup');
    const byToken = rows.filter({ hasText: 'Paused new work on gpu-node-a' });
    await expect(byToken).toContainText('Admin token · deploy-bot');
    // The owner is named as every admin page names an account, with its card.
    const owner = { name: 'Grace Example grace@example.test' };
    await expect(byToken.getByRole('link', owner)).toHaveAttribute(
      'href',
      `/admin/users/${OWNER.account_id}`,
    );
    const shared = rows.filter({ hasText: 'Used the shared recovery token' });
    await expect(shared.getByText('No person attached')).toBeVisible();
    // Each actor line is shown whole, never cut off by the column.
    for (const row of [byToken, shared]) {
      const actor = row.getByRole('rowheader').locator(':scope > span').first();
      expect(await actor.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(
        true,
      );
    }
    await noSidewaysScroll(page);
    await page.screenshot({ path: testInfo.outputPath('audit.png'), fullPage: true });

    // One row opens at a time; each one's details wrap inside the row.
    const wraps = (row: typeof byToken) =>
      row.locator('dl').evaluate((element) => element.scrollWidth <= element.clientWidth);
    await byToken.getByRole('button', { name: /Paused new work/ }).click();
    await expect(byToken.locator('dl').getByRole('link', owner)).toHaveAttribute(
      'href',
      `/admin/users/${OWNER.account_id}`,
    );
    expect(await wraps(byToken)).toBe(true);
    await shared.getByRole('button', { name: /Used the shared recovery token/ }).click();
    await expect(shared).toContainText('No person is attached to this action');
    expect(await wraps(shared)).toBe(true);
    await noSidewaysScroll(page);
    await page.screenshot({ path: testInfo.outputPath('audit-details.png'), fullPage: true });
  });
}
