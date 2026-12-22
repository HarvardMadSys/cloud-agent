import { type Page } from '@playwright/test';
import { host } from '../src/app/(agents)/admin/hosts/capacityTestFixtures';
import { noUnknownCalls } from './fixture';
import { barSlide, settled } from './motion';
import { expect, test } from './network-change';

const now = Date.UTC(2026, 11, 20, 12);
const iso = (time: number) => new Date(time).toISOString();
const USERS = [
  '01JF8Z6Q3V0R5K7N2M4P6T8W9Y',
  'a-very-long-account-identifier-for-a-visiting-researcher',
];
const MODELS = ['claude-sonnet-4-5-20250929', 'anthropic/claude-opus-4-1-20250805-thinking'];

function aggregate(runs: number) {
  return {
    run_count: runs,
    totals: {
      tokens_in: runs * 40_000,
      tokens_out: runs * 1_000,
      cache_read: runs * 20_000,
      cache_write: null,
      reasoning: null,
    },
    unknown_rows: {
      tokens_in: 0,
      tokens_out: 0,
      cache_read: 0,
      cache_write: 0,
      reasoning: 0,
    },
    status_counts: { available: runs, partial: 0, pending: 0, unavailable: 0 },
    active_runs: 0,
  };
}

const ranked = (keys: string[]) => ({
  group_count: keys.length,
  groups: keys.map((key, index) => ({ key, usage: aggregate(8 - index) })),
  other: null,
});

const usage = {
  summary: aggregate(15),
  days: [
    {
      date: iso(now).slice(0, 10),
      since: iso(now - 86_400_000),
      until: iso(now),
      usage: aggregate(15),
    },
  ],
  by_user: ranked(USERS),
  by_model: ranked(MODELS),
  accounts: {},
  provided_cost: null,
};

const sessions = {
  conversations: [0, 1].map((index) => ({
    thread_id: `thread_${index}`,
    title: 'Fix the flaky scheduler test that times out under load',
    user_id: USERS[index],
    repo: 'example/cloud-agent',
    created_at: iso(now - 7_200_000),
    last_activity_at: iso(now - 3_600_000),
    last_matching_turn_at: iso(now - 3_600_000),
    archived_at: null,
    deleted_at: null,
    state: 'succeeded',
    turn_count: 3,
    latest_job_id: `ajob_${index}`,
    latest_turn_no: 3,
    latest_turn_state: 'succeeded',
    latest_runtime: 'claude-code',
    latest_model: MODELS[index],
  })),
  next_cursor: null,
  since: iso(now - 7 * 86_400_000),
  until: iso(now),
};

const settings = {
  revision: 1,
  definitions: [
    ['site.app_name', 'Appearance', 'Application name'],
    ['accounts.signup_enabled', 'Accounts', 'Registration enabled'],
  ].map(([key, category, label]) => ({
    key,
    category,
    label,
    kind: 'string',
    default: '',
    secret: false,
    description: `${label}.`,
  })),
  values: { 'site.app_name': 'Cloud Agent', 'accounts.signup_enabled': 'true' },
  secret_configured: {},
  setup: { required: false, groups: [], bootstrap_missing: [] },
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
  await page.route('**/api/admin/agent/settings', (route) => route.fulfill({ json: settings }));
  await page.route('**/api/admin/agent/usage?*', (route) => route.fulfill({ json: usage }));
  await page.route('**/api/admin/agent/conversations?*', (route) =>
    route.fulfill({ json: sessions }),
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
}

const sections = (page: Page) => page.getByRole('navigation', { name: 'Admin sections' });

test.beforeEach(async ({ page }) => {
  await asAdministrator(page);
});
test.afterEach(noUnknownCalls);

test('the sections are in named groups, and /admin/servers opens Servers', async ({ page }) => {
  await page.goto('/admin/servers');
  await expect(page).toHaveURL(/\/admin\/hosts$/);
  const servers = sections(page).getByRole('link', { name: 'Servers' });
  await expect(servers).toHaveAttribute('aria-current', 'page');
  await expect(
    sections(page).getByRole('group', { name: 'Infrastructure' }).getByRole('link'),
  ).toHaveText(['Servers', 'Sandboxes']);
  await expect(
    sections(page).getByRole('group', { name: 'Diagnostics' }).getByRole('link'),
  ).toHaveText(['Activity', 'Measurements', 'Database']);
});

test('an admin address that matches no page says so and keeps the sections', async ({ page }) => {
  // The session gate renders admin pages in the browser, so this answer's status is 200.
  await page.goto('/admin/no-such-page');
  await expect(page.getByText('Page not found')).toBeVisible();
  await expect(page).toHaveTitle(/^Page not found · Admin/);
  await expect(sections(page).locator('[aria-current]')).toHaveCount(0);
  await sections(page).getByRole('link', { name: 'Usage' }).click();
  await expect(page).toHaveURL(/\/admin\/usage\?/);
  await expect(sections(page).getByRole('link', { name: 'Usage' })).toHaveAttribute(
    'aria-current',
    'page',
  );
});

test('the bar of the current section slides to the one clicked', async ({ page }) => {
  await page.goto('/admin/usage');
  const settingsLink = sections(page).getByRole('link', { name: 'Settings' });
  await expect(sections(page).locator('[data-active-row-bar]')).toHaveCount(1);
  await settled(page.locator('#agents-sidebar'));
  const { pressedAt, startsAt, endsAt } = await barSlide(settingsLink);
  expect(Math.abs(startsAt - pressedAt)).toBeLessThan(1);
  expect(Math.abs(endsAt - startsAt)).toBeGreaterThan(20);
  // The bar is in its row, and only there.
  await expect(settingsLink.locator('[data-active-row-bar]')).toHaveCount(1);
  await expect(sections(page).locator('[data-active-row-bar]')).toHaveCount(1);
});

test.describe('beside the task list at 1,100px', () => {
  test.use({ viewport: { width: 1100, height: 760 } });

  test('Activity lists sessions without spilling sideways', async ({ page }) => {
    await page.goto('/admin/activity');
    const table = page.getByRole('region', { name: 'Sessions table' });
    const session = table.getByRole('rowheader').first();
    await expect(session.getByText(`claude-code · ${MODELS[0]}`)).toBeVisible();
    await expect(table.getByRole('columnheader', { name: 'Latest agent / model' })).toBeHidden();
    await expect(table.getByRole('columnheader', { name: 'Last activity' })).toBeVisible();
    expect(await table.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
  });

  test('Usage shows every model name whole, and every user as admin pages name one', async ({
    page,
  }) => {
    await page.goto('/admin/usage');
    for (const name of MODELS) {
      const button = page.getByRole('button', { name: `Show only ${name}` });
      await expect(button).toHaveText(name);
      expect(await button.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
    }
    for (const name of USERS) {
      const id = page.getByRole('button', { name: `…${name.slice(-6)}` });
      await expect(id).toBeVisible();
      expect(await id.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
      await expect(page.getByRole('button', { name: `Show only ${name}` })).toBeAttached();
    }
  });
});

test.describe('at 1,084px', () => {
  test.use({ viewport: { width: 1084, height: 685 } });

  test('the sections stay in one place from page to page, whatever each page says', async ({
    page,
  }) => {
    const tops: Record<string, number> = {};
    for (const path of ['/admin/hosts', '/admin/usage', '/admin/settings', '/admin/users']) {
      await page.goto(path);
      const strip = sections(page);
      await expect(strip.locator('[aria-current="page"]')).toBeVisible();
      tops[path] = (await strip.boundingBox())!.y;
    }
    expect(new Set(Object.values(tops)).size, JSON.stringify(tops)).toBe(1);
  });

  test('Add server says why it is unavailable, and the retry it names is below it', async ({
    page,
  }) => {
    await page.goto('/admin/hosts');
    const add = page.getByRole('button', { name: 'Add server' });
    await expect(add).toHaveAttribute('aria-disabled', 'true');
    await expect(add).toHaveAccessibleDescription(
      /Use Refresh resource state, below, to try again/,
    );
    const retry = page.getByRole('button', { name: 'Refresh resource state' });
    await expect(retry).toBeVisible();
    const above = (await add.boundingBox())!;
    expect((await retry.boundingBox())!.y).toBeGreaterThan(above.y + above.height);
  });

  test("a page's description keeps to one line, and its (i) opens the rest", async ({ page }) => {
    await page.goto('/admin/usage');
    const line = page.getByText('Review the token usage agents reported', { exact: false });
    await expect(line).toBeVisible();
    expect((await line.boundingBox())!.height).toBeLessThanOrEqual(20);
    await page.getByRole('button', { name: 'About Usage' }).click();
    await expect(page.getByRole('dialog', { name: 'About Usage' })).toContainText(
      'Only calls an agent can tie to a turn are counted',
    );
  });
});

test.describe('at 1,440px', () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test('Activity gives the latest agent and model their own column', async ({ page }) => {
    await page.goto('/admin/activity');
    const table = page.getByRole('region', { name: 'Sessions table' });
    await expect(table.getByRole('columnheader', { name: 'Latest agent / model' })).toBeVisible();
    await expect(table.getByRole('cell', { name: `claude-code · ${MODELS[0]}` })).toBeVisible();
    expect(await table.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
  });

  test("a server's status and load are level with the figures beside them", async ({ page }) => {
    await page.route('**/api/admin/agent/servers', (route) =>
      route.fulfill({
        json: {
          allocations: [],
          hosts: [
            {
              host: 'lab-box',
              compute_node_id: null,
              allocation_id: null,
              retained_groups: 1,
              status: 'online',
            },
          ],
          active_host: null,
          observed_at: iso(now),
        },
      }),
    );
    await page.route('**/api/admin/agent/runner-hosts', (route) =>
      route.fulfill({
        json: {
          hosts: [host({ host: 'lab-box' })],
          active_host: null,
          execution_profile: 'untrusted-kata-v1',
          host_settings: {},
          host_setting_definitions: [],
          runtime_versions: {},
          observed_at: iso(now),
        },
      }),
    );
    await page.goto('/admin/hosts');
    const row = page.getByRole('table', { name: 'Server inventory' }).getByRole('row').nth(1);
    await expect(row).toContainText('33%');
    const tops = await row.evaluate((element) =>
      ['Online', '2 / 3', '37%', '33%'].map((text) => {
        const words = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
        while (words.nextNode() && words.currentNode.textContent !== text);
        const range = document.createRange();
        range.selectNodeContents(words.currentNode);
        return range.getBoundingClientRect().top;
      }),
    );
    expect(Math.max(...tops) - Math.min(...tops), JSON.stringify(tops)).toBeLessThan(0.5);
  });

  test('Usage ranks users and models side by side, names whole', async ({ page }) => {
    await page.goto('/admin/usage');
    const users = await page.getByRole('region', { name: 'Users' }).boundingBox();
    const models = await page.getByRole('region', { name: 'Models' }).boundingBox();
    expect(users!.y).toBe(models!.y);
    for (const name of [...USERS, ...MODELS]) {
      const button = page.getByRole('button', { name: `Show only ${name}` });
      expect(await button.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
    }
  });
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 404, height: 760 } });

  test('the sections open from the header, with the current one marked', async ({ page }) => {
    await page.goto('/admin/activity');
    await expect(sections(page)).toBeHidden();
    await page.getByRole('button', { name: 'Expand admin sections' }).click();
    const group = sections(page).getByRole('group', { name: 'Diagnostics' });
    await expect(group.getByText('Diagnostics')).toBeVisible();
    await expect(group.getByRole('link', { name: 'Activity' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    await sections(page).getByRole('link', { name: 'Usage' }).click();
    await expect(page).toHaveURL(/\/admin\/usage/);
    await expect(sections(page)).toBeHidden();
  });

  test('a description longer than the screen is cut, and the page does not scroll sideways', async ({
    page,
  }) => {
    for (const [path, name] of [
      ['/admin/sandboxes', 'Sandboxes'],
      ['/admin/measurements', 'Measurements'],
      ['/admin/database', 'Database'],
    ]) {
      await page.goto(path);
      await expect(page.getByRole('button', { name: `About ${name}` })).toBeVisible();
      const wide = await page.getByRole('heading', { level: 1, name }).evaluate((heading) => {
        const over = [];
        for (let box = heading.parentElement; box; box = box.parentElement)
          if (box.scrollWidth > box.clientWidth) over.push(box.className);
        return over;
      });
      expect(wide, path).toEqual([]);
    }
  });
});
