import { type Page } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { hintRoom } from './hintRoom';
import { expect, test } from './network-change';

const now = Date.UTC(2026, 11, 20, 12);
const iso = (time: number) => new Date(time).toISOString();
const ADA = '01JF8Z6Q3V0R5K7N2M4P6T8W9Y';
const VISITOR = 'a-very-long-account-identifier-for-a-visiting-researcher';
const MODEL = 'claude-sonnet-4-5-20250929';

const accounts = [
  {
    id: ADA,
    email: 'ada@example.com',
    email_verified: true,
    status: 'active',
    is_admin: false,
    waitlist: { status: 'approved', version: 1 },
    created_at: iso(now - 30 * 86_400_000),
    identity: { user_name: 'Ada Lovelace', label: 'ada@example.com' },
  },
];

function sessions(userId: string | null) {
  const rows = [ADA, VISITOR].map((owner, index) => ({
    thread_id: `thread_${index}`,
    title: index ? null : 'Fix the flaky scheduler test that times out under load',
    user_id: owner,
    repo: 'example/cloud-agent',
    project_name: null,
    project_repositories: [],
    created_at: iso(now - 7_200_000),
    last_activity_at: iso(now - 3_600_000),
    last_matching_turn_at: iso(now - 3_600_000),
    archived_at: null,
    deleted_at: null,
    state: 'idle',
    turn_count: 3,
    latest_job_id: `ajob_${index}`,
    latest_turn_no: 3,
    latest_turn_state: 'failed',
    latest_runtime: 'claude-code',
    latest_model: MODEL,
  }));
  return {
    conversations: rows.filter((row) => !userId || row.user_id === userId),
    next_cursor: null,
    since: iso(now - 7 * 86_400_000),
    until: iso(now),
  };
}

const run = {
  id: 'ajob_failed',
  title: null,
  thread_id: 'thread_0',
  turn_no: 1,
  user_id: ADA,
  repo: null,
  project_name: null,
  project_repositories: [],
  runtime: 'claude-code',
  model: MODEL,
  reasoning_effort: null,
  execution_profile: 'untrusted-kata-v1',
  state: 'failed',
  created_at: iso(now - 600_000),
  updated_at: iso(now - 540_000),
  hosts: ['runner-host-a'],
  physical_hosts: ['atlas'],
  tool_calls: 0,
  resource_summary: null,
};

const failedTurn = {
  run,
  attempts: [
    {
      attempt_id: 7,
      attempt_no: 1,
      host: 'runner-host-a',
      physical_host: 'atlas',
      status: 'finished',
      started_at: iso(now - 590_000),
      finished_at: iso(now - 540_000),
    },
  ],
  usage: {
    runtime: {
      source: 'runtime',
      input_tokens: null,
      output_tokens: null,
      cache_read_tokens: null,
    },
  },
  session_statistics: null,
  sandbox_id: 'sbx_4f2e',
  failure: { reason: 'agent_exited', exit_code: 137 },
};

async function asAdministrator(page: Page) {
  // Pages this spec opens only to leave.
  for (const pattern of ['**/api/admin/**', '**/api/v1/admin/**']) {
    await page.route(pattern, (route) =>
      route.fulfill({ status: 503, json: { detail: 'Not part of this test' } }),
    );
  }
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
  await page.route('**/api/admin/agent/conversations?*', (route) =>
    route.fulfill({ json: sessions(new URL(route.request().url()).searchParams.get('user_id')) }),
  );
  await page.route('**/api/v1/admin/accounts?*', (route) => {
    const q = new URL(route.request().url()).searchParams.get('q')?.toLowerCase() ?? '';
    const found = accounts.filter((account) =>
      [account.id, account.email, account.identity.user_name].some((value) =>
        value.toLowerCase().includes(q),
      ),
    );
    return route.fulfill({ json: { accounts: found, total: found.length } });
  });
  await page.route('**/api/v1/admin/accounts/lookup?*', (route) => {
    const ids = new URL(route.request().url()).searchParams.getAll('id');
    return route.fulfill({
      json: { accounts: accounts.filter((account) => ids.includes(account.id)) },
    });
  });
  await page.route('**/api/admin/agent/runs/ajob_failed', (route) =>
    route.fulfill({ json: failedTurn }),
  );
  await page.route('**/api/admin/agent/runs/ajob_failed/attempts/7/trajectory', (route) =>
    route.fulfill({
      json: {
        attempt_id: 7,
        attempt_no: 1,
        status: 'finished',
        continuity_mode: 'cold',
        context_status: 'live',
        duration_ms: 50_000,
        tool_time_ms: null,
        tool_timing_exact: false,
        spans: [],
        spans_cut: false,
        member_window: null,
      },
    }),
  );
  await page.route('**/api/admin/agent/measurements?*', (route) =>
    route.fulfill({
      json: { measurements: [], count: 0, limit: 1, next_cursor: null },
    }),
  );
}

test.beforeEach(async ({ page }) => {
  await asAdministrator(page);
});
test.afterEach(noUnknownCalls);

test.describe('with a finger', () => {
  test.use({ viewport: { width: 1100, height: 760 }, hasTouch: true });

  test('the filter of a row lies beside the name, which is a link', async ({ page }) => {
    await page.goto('/admin/activity');
    const row = page
      .getByRole('region', { name: 'Sessions table' })
      .getByRole('row')
      .filter({ hasText: 'Ada Lovelace' });
    const filter = (await row.getByRole('button', { name: /^Show only/ }).boundingBox())!;
    const name = (await row.getByRole('link', { name: /^Ada Lovelace/ }).boundingBox())!;
    expect(filter.width).toBeGreaterThanOrEqual(44);
    expect(filter.x - (name.x + name.width)).toBeGreaterThan(-0.01);
  });
});

test.describe('beside the task list at 1,100px', () => {
  test.use({ viewport: { width: 1100, height: 760 } });

  test('Activity finds a user by name and moves focus with the filter', async ({ page }) => {
    await page.goto('/admin/activity');
    const table = page.getByRole('region', { name: 'Sessions table' });
    await expect(table.getByRole('rowheader')).toHaveCount(2);
    const toolbar = page.getByRole('group', { name: 'Filters' });
    const field = toolbar.getByLabel('User', { exact: true });
    await field.fill('lovelace');
    const option = page.getByRole('option', { name: 'Ada Lovelace · ada@example.com' });
    await expect(option).toBeVisible();
    await field.press('ArrowDown');
    await field.press('Enter');

    const remove = toolbar.getByRole('button', { name: 'Remove the user filter' });
    await expect(remove).toBeFocused();
    await expect(toolbar.getByTitle(`Ada Lovelace · ada@example.com · ${ADA}`)).toBeVisible();
    await expect(page).toHaveURL(new RegExp(`user_id=${ADA}`));
    await expect(table.getByRole('rowheader')).toHaveCount(1);
    expect(await table.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);

    await remove.press('Enter');
    await expect(field).toBeFocused();
    await expect(page).not.toHaveURL(/user_id=/);
    await expect(table.getByRole('rowheader')).toHaveCount(2);

    await field.fill('ada@');
    await field.press('Enter');
    await expect(remove).toBeFocused();
    await expect(page).toHaveURL(new RegExp(`user_id=${ADA}`));
    await expect(table.getByRole('rowheader')).toHaveCount(1);
  });

  test('a row narrows Activity to its user, and the filters stay within the page', async ({
    page,
  }) => {
    await page.goto('/admin/activity');
    const table = page.getByRole('region', { name: 'Sessions table' });
    const button = table.getByRole('button', { name: `Show only ${VISITOR}` });
    const id = table.getByRole('button', { name: `…${VISITOR.slice(-6)}` }).first();
    await expect(id).toBeVisible();
    expect(await id.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
    expect(await table.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
    await button.click();
    await expect(page).toHaveURL(new RegExp(`user_id=${VISITOR}`));
    await expect(table.getByRole('rowheader')).toHaveCount(1);

    const card = (await page.getByRole('group', { name: 'Level' }).boundingBox())!;
    for (const control of [
      page.getByRole('button', { name: 'Remove the user filter' }),
      page.getByLabel('Turn created'),
      page.getByLabel('Turn result'),
      page.getByRole('button', { name: 'Refresh' }),
    ]) {
      const box = (await control.boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(card.x);
      expect(box.x + box.width).toBeLessThanOrEqual(card.x + card.width);
    }
    await expect(page.getByLabel('Turn result')).toHaveText('All sessions');
  });

  test('an email with room for only a few letters is left out, and the card has it', async ({
    page,
  }) => {
    await page.goto('/admin/activity');
    const table = page.getByRole('region', { name: 'Sessions table' });
    // The email stays in the link's name, for a screen reader.
    const link = table.getByRole('link', { name: 'Ada Lovelace ada@example.com' });
    await expect(link).toBeVisible();
    const email = () =>
      link.evaluate((element) => {
        const [name, contact] = element.children;
        const box = contact.getBoundingClientRect();
        const text = contact.firstElementChild!.getBoundingClientRect();
        return {
          sizes: [name, contact].map((part) => getComputedStyle(part).fontSize),
          drawn: text.top < box.bottom && text.width > 0,
        };
      });
    expect(await email()).toEqual({ sizes: ['12px', '12px'], drawn: false });
    await link.focus();
    await expect(page.getByRole('group', { name: 'About Ada Lovelace' })).toContainText(
      'ada@example.com',
    );
    // With room for all of it, it is drawn again.
    await link.evaluate((element) => {
      element.closest('td')!.style.minWidth = '24rem';
      element.closest('td')!.style.maxWidth = 'none';
      element.closest('table')!.style.tableLayout = 'auto';
    });
    await expect.poll(async () => (await email()).drawn).toBe(true);
  });

  test('a failed turn says why, links its people and places, and names its server', async ({
    page,
  }) => {
    await page.goto('/admin/runs/ajob_failed');
    const failure = page.getByRole('region', { name: 'Why it failed' });
    await expect(failure).toContainText(
      'The agent exited before it finished the turn. It exited with code 137',
    );
    await expect(page.getByRole('link', { name: 'ada@example.com' })).toHaveAttribute(
      'href',
      `/admin/users/${ADA}`,
    );
    await expect(page.getByRole('link', { name: 'sbx_4f2e' })).toHaveAttribute(
      'href',
      '/admin/sandboxes/sbx_4f2e',
    );
    const server = page.getByRole('link', { name: 'atlas' });
    await expect(server).toHaveAttribute('title', 'atlas · host ID runner-host-a');
    await expect(page.getByText('runner-host-a')).toHaveCount(0);
    await expect(
      page.getByText('Unavailable: the turn recorded no agent activity to estimate them from.'),
    ).toBeVisible();
  });
});

test.describe('beside the task list at 1,280px', () => {
  test.use({ viewport: { width: 1280, height: 720 } });

  test('the Sandboxes search shows its whole hint, and its row stays within the page', async ({
    page,
  }) => {
    await page.route('**/api/admin/agent/sandboxes?*', (route) =>
      route.fulfill({
        json: { sandboxes: [], next_cursor: null, total_count: 0, observed_at: iso(now) },
      }),
    );
    await page.goto('/admin/sandboxes');
    const search = page.getByRole('searchbox', { name: 'Search sandboxes' });
    expect(await hintRoom(search)).toBeGreaterThanOrEqual(0);
    // The row the field stands in, around its frame and its label.
    const row = search.locator('xpath=ancestor::div[2]');
    expect(await row.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
  });
});

test('the Sandboxes sort and its direction wrap to the next row together', async ({ page }) => {
  await page.route('**/api/admin/agent/sandboxes?*', (route) =>
    route.fulfill({
      json: { sandboxes: [], next_cursor: null, observed_at: iso(now), total_count: 0 },
    }),
  );
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.goto('/admin/sandboxes');
  await expect(page.getByText(/^Showing 0 of 0/)).toBeVisible();
  const top = async (role: 'searchbox' | 'combobox' | 'button', name: string) =>
    (await page.getByRole(role, { name }).boundingBox())!.y;
  const sort = await top('combobox', 'Sort sandboxes');
  expect(sort).toBeGreaterThan(await top('searchbox', 'Search sandboxes'));
  expect(await top('button', 'Sort descending')).toBe(sort);
});
