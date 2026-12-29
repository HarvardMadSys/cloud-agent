import { type Page } from '@playwright/test';
import { settled } from './motion';
import { expect, test } from './network-change';
import { asUsageAdministrator, USAGE_USERS } from './adminUsageFixtures';

const ADA = '01M8KVSB4Q2N7X1C9D3F5G8W9Y';
const OTHER = '01M8KVSBZZZZZZZZZZZZZK0000';

function account(id: string, name: string, email: string) {
  return {
    id,
    email,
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
      email,
      email_verified: true,
      login_name: null,
      phone: null,
      has_password: true,
      identity_verified: true,
      user_name: name,
      label: email,
    },
  };
}

function entry(id: number, over: Record<string, unknown> = {}) {
  return {
    id,
    action: 'agent.local_account.approve',
    category: 'accounts',
    kind: 'change',
    actor_id: `admin:${ADA}`,
    actor_type: 'admin',
    actor_account_id: ADA,
    actor_label: 'Ada Example',
    actor_deleted: false,
    admin_ip: '203.0.113.9',
    target_user_id: OTHER,
    subject_label: 'Ada Example',
    subject_deleted: false,
    target_type: 'account',
    target_id: OTHER,
    target_label: null,
    details: null,
    success: true,
    outcome: 'applied',
    result: null,
    result_at: null,
    progress_at: null,
    reason: null,
    created_at: '2026-11-02T15:00:00Z',
    ...over,
  };
}

async function asAdministrator(page: Page) {
  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({
      json: {
        id: '01VIEWER',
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
        runtime_versions: {},
        observed_at: null,
        execution_profile: 'untrusted-kata-v1',
        host_settings: {},
        host_setting_definitions: [],
      },
    }),
  );
  await page.route('**/api/admin/agent/audit-log*', (route) =>
    route.fulfill({
      json: {
        entries: [
          entry(2),
          entry(1, {
            action: 'agent.local_account.suspend',
            actor_id: `admin:${OTHER}`,
            actor_account_id: OTHER,
            target_user_id: ADA,
            target_id: ADA,
          }),
        ],
        next_before: null,
        write_failures: { count: 0, latest_at: null },
      },
    }),
  );
  await page.route('**/api/v1/admin/accounts/lookup?*', (route) =>
    route.fulfill({
      json: {
        accounts: [
          account(ADA, 'Ada Example', 'ada@example.test'),
          account(OTHER, 'ada  example', 'other@example.test'),
        ],
      },
    }),
  );
}

async function cardPlacement(page: Page, name = 'Ada Example') {
  return page.getByRole('group', { name: `About ${name}` }).evaluate((card) => {
    const box = card.getBoundingClientRect();
    let onTop = true;
    for (const x of [0.1, 0.5, 0.9]) {
      for (const y of [0.1, 0.5, 0.9]) {
        const top = document.elementFromPoint(box.left + box.width * x, box.top + box.height * y);
        onTop &&= !!top && card.contains(top);
      }
    }
    return { left: box.left, right: box.right, top: box.top, bottom: box.bottom, onTop };
  });
}

test.describe('at the width an administrator reads it', () => {
  test.use({ viewport: { width: 1100, height: 760 } });

  test('the card opens on focus, Tab reaches its Copy button and Escape closes it', async ({
    page,
  }) => {
    await asAdministrator(page);
    await page.goto('/admin/audit');
    const actor = page.getByRole('link', { name: 'Ada Example ada@example.test' }).first();
    await expect(actor).toBeVisible();
    await expect(page.getByRole('img', { name: 'Same name as another account' })).toHaveCount(2);

    await actor.focus();

    const card = page.getByRole('group', { name: 'About Ada Example', exact: true });
    await expect(card).toBeVisible();
    await expect(card).toContainText(ADA);
    await expect(card.getByRole('link', { name: 'other@example.test' })).toHaveAttribute(
      'href',
      `/admin/users/${OTHER}`,
    );
    const placed = await cardPlacement(page);
    expect(placed.onTop).toBe(true);
    expect(placed.left).toBeGreaterThanOrEqual(0);
    expect(placed.right).toBeLessThanOrEqual(1100);
    expect(placed.bottom).toBeLessThanOrEqual(760);

    await page.keyboard.press('Tab');
    await expect(card.getByRole('link', { name: 'other@example.test' })).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(card.getByRole('button', { name: 'Copy the account ID' })).toBeFocused();

    await page.keyboard.press('Escape');
    await expect(card).toBeHidden();
    await expect(actor).toBeFocused();

    await page.keyboard.press('Shift+Tab');
    await page.keyboard.press('Tab');
    await expect(actor).toBeFocused();
    await expect(card).toBeVisible();
    await page.keyboard.press('Shift+Tab');
    await expect(card).toBeHidden();
  });

  test('the card opens over the drawer of an entry, and Escape closes the card alone', async ({
    page,
  }) => {
    await asAdministrator(page);
    await page.goto('/admin/audit');
    await page.getByRole('row').nth(1).getByRole('button').first().click();
    const drawer = page.getByRole('dialog');
    const name = drawer.getByRole('link', { name: 'Ada Example ada@example.test' }).first();
    await name.focus();
    const card = page.getByRole('group', { name: 'About Ada Example' });
    await expect(card).toBeVisible();
    await settled(drawer);
    const placed = await cardPlacement(page);
    expect(placed.onTop).toBe(true);
    expect(placed.right).toBeLessThanOrEqual(1100);

    await page.keyboard.press('Escape');
    await expect(card).toBeHidden();
    await expect(drawer).toBeVisible();
    await expect(name).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(drawer).toBeHidden();
  });

  test('a card in the Usage ranking covers the names of the rows under it', async ({ page }) => {
    await asUsageAdministrator(page);
    await page.route('**/api/v1/admin/accounts/lookup?*', (route) =>
      route.fulfill({
        json: {
          accounts: USAGE_USERS.map((id, index) => ({
            ...account(id, `Person ${index}`, `person${index}@example.test`),
            is_admin: false,
          })),
        },
      }),
    );
    await page.goto('/admin/usage');
    await page.getByRole('link', { name: 'Person 0 person0@example.test' }).focus();
    await expect(page.getByRole('group', { name: 'About Person 0' })).toBeVisible();
    expect((await cardPlacement(page, 'Person 0')).onTop).toBe(true);
  });

  test('the card opens when the pointer rests on a name, and Escape closes it', async ({
    page,
  }) => {
    await asAdministrator(page);
    await page.goto('/admin/audit');
    const search = page.getByRole('searchbox').first();
    await search.focus();
    const actor = page.getByRole('link', { name: 'Ada Example ada@example.test' }).first();
    await actor.hover();
    const card = page.getByRole('group', { name: 'About Ada Example', exact: true });
    await expect(card).toBeVisible();

    await page.keyboard.press('Escape');
    await expect(card).toBeHidden();
    await expect(search).toBeFocused();
  });

  test("a card in People's list opens over the rows under it, inside the screen", async ({
    page,
  }) => {
    await asAdministrator(page);
    const people = [
      account(ADA, 'Ada Example', 'ada@example.test'),
      account(OTHER, 'ada  example', 'other@example.test'),
      ...[1, 2, 3, 4].map((n) => account(`01PERSON${n}`, `Person ${n}`, `p${n}@example.test`)),
    ];
    await page.route('**/api/v1/admin/accounts?*', (route) =>
      route.fulfill({ json: { accounts: people, total: people.length, counts: { all: 6 } } }),
    );
    await page.goto('/admin/users');
    const name = page.getByRole('link', { name: 'Ada Example', exact: true });
    await expect(name).toBeVisible();
    await expect(page.getByRole('img', { name: 'Same name as another account' })).toHaveCount(2);

    await page.getByRole('button', { name: 'About Ada Example', exact: true }).click();

    const card = page.getByRole('group', { name: 'About Ada Example', exact: true });
    await expect(card).toBeVisible();
    await expect(card).toContainText(ADA);
    const placed = await cardPlacement(page);
    expect(placed.onTop).toBe(true);
    expect(placed.left).toBeGreaterThanOrEqual(0);
    expect(placed.right).toBeLessThanOrEqual(1100);
    expect(placed.bottom).toBeLessThanOrEqual(760);
  });
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 404, height: 760 }, isMobile: true, hasTouch: true });

  test('a tap on the initial opens the card, and another tap closes it', async ({ page }) => {
    await asAdministrator(page);
    await page.goto('/admin/audit');
    const initial = page.getByRole('button', { name: 'About Ada Example', exact: true }).first();
    await initial.tap();
    const card = page.getByRole('group', { name: 'About Ada Example', exact: true });
    await expect(card).toBeVisible();
    await expect(card).toContainText(ADA);
    await initial.tap();
    await expect(card).toBeHidden();
  });

  test('the card fits the screen', async ({ page }) => {
    await asAdministrator(page);
    await page.goto('/admin/audit');
    const actor = page.getByRole('link', { name: 'Ada Example ada@example.test' }).first();
    await actor.focus();
    await expect(page.getByRole('group', { name: 'About Ada Example', exact: true })).toBeVisible();
    const placed = await cardPlacement(page);
    expect(placed.onTop).toBe(true);
    expect(placed.left).toBeGreaterThanOrEqual(0);
    expect(placed.right).toBeLessThanOrEqual(404);
  });
});
