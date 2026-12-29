import { type Locator, type Page } from '@playwright/test';
import { hintRoom } from './hintRoom';
import { settled } from './motion';
import { expect, test } from './network-change';

function entry(id: number, over: Record<string, unknown> = {}) {
  return {
    id,
    action: 'agent.runner_host.drain',
    category: 'servers',
    kind: 'change',
    actor_id: 'admin:01LEAD',
    actor_type: 'admin',
    actor_account_id: '01LEAD',
    actor_label: 'lead@example.test',
    actor_deleted: false,
    actor_erased: false,
    admin_ip: '203.0.113.9',
    target_user_id: null,
    subject_label: null,
    subject_deleted: false,
    subject_erased: false,
    target_type: 'host',
    target_id: 'runner-a',
    target_label: null,
    details: { host: 'runner-a' },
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

const ENTRIES = [
  entry(3, {
    action: 'agent.host_settings.set',
    category: 'settings',
    target_type: 'setting',
    target_id: 'host_defaults',
    details: {
      changes: { agent_timeout_s: { previous: 3600, value: 7200 } },
    },
  }),
  entry(2, {
    action: 'agent.compute.server.add',
    outcome: 'requested',
    target_type: 'compute_operation',
    target_id: 'op-1',
    details: { operation_id: 'op-1' },
    created_at: '2026-11-01T09:00:00Z',
    progress_at: '2026-11-01T09:05:00Z',
  }),
  entry(1),
];

async function asAdministrator(page: Page, asked: URL[]) {
  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({
      json: {
        id: '01LEAD',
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
        host_setting_definitions: [
          {
            key: 'agent_timeout_s',
            env: 'AGENT_TIMEOUT_S',
            label: 'Turn time limit',
            description: '',
            unit: 'seconds',
            default: 3600,
            minimum: 60,
            maximum: 86400,
            scope: 'runner',
          },
        ],
      },
    }),
  );
  await page.route('**/api/admin/agent/audit-log?*', (route) => {
    asked.push(new URL(route.request().url()));
    route.fulfill({
      json: { entries: ENTRIES, next_before: null, write_failures: { count: 0, latest_at: null } },
    });
  });
  await page.route('**/api/admin/agent/audit-log', (route) => {
    asked.push(new URL(route.request().url()));
    route.fulfill({
      json: { entries: ENTRIES, next_before: null, write_failures: { count: 0, latest_at: null } },
    });
  });
}

const row = (page: Page, name: RegExp | string) =>
  page.getByRole('row').filter({ has: page.getByRole('button', { name }) });
const filterPanel = (page: Page) => page.getByRole('dialog', { name: 'Filter' });

/** The height of every control over the log, those behind Filter included, which it opens. */
async function controlHeights(page: Page): Promise<number[]> {
  await page.getByRole('button', { name: /^Filter/ }).click();
  await expect(filterPanel(page)).toBeFocused();
  // The panel grows as it opens.
  await settled(filterPanel(page));
  return page
    .locator('#agents-workspace :is(.ui-button, .ui-icon-button, .ui-segment, [data-search-field])')
    .or(filterPanel(page).locator('.ui-input, [data-search-field]'))
    .evaluateAll((controls) => controls.map((control) => control.getBoundingClientRect().height));
}

test.describe('at the width an administrator reads it', () => {
  test.use({ viewport: { width: 1100, height: 760 } });

  test('filters reach the server and the address bar, and Export saves what they match', async ({
    page,
  }) => {
    const asked: URL[] = [];
    await asAdministrator(page, asked);
    await page.goto('/admin/audit');
    await expect(page.getByText('Paused new work on runner-a')).toBeVisible();
    await expect(page.getByText(/Stale: still in progress, no update for \d+ d/)).toBeVisible();

    await page.keyboard.press('/');
    await expect(page.getByRole('searchbox', { name: 'Search' })).toBeFocused();
    await page.keyboard.type('runner');
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/\?q=runner$/);
    await page.getByRole('button', { name: 'Filter' }).click();
    const panel = filterPanel(page);
    await panel.getByRole('searchbox', { name: 'By' }).fill('lead');
    await panel.getByRole('combobox', { name: 'Period' }).click();
    await page.getByRole('option', { name: 'Dates…' }).click();
    // A menu of the panel is part of it: choosing there leaves the panel open.
    await panel.getByLabel('From').fill('2026-11-01');

    await expect(page).toHaveURL(/\/admin\/audit\?q=runner&actor=lead&from=2026-11-01$/);
    await expect.poll(() => asked.at(-1)?.searchParams.get('since')).toBeTruthy();
    const last = asked.at(-1)!.searchParams;
    expect(last.get('q')).toBe('runner');
    expect(last.get('actor')).toBe('lead');
    expect(Date.parse(last.get('since') ?? '')).not.toBeNaN();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('button', { name: 'Filter 2' })).toBeFocused();

    // A press anywhere on a row opens it.
    const change = row(page, 'Changed Turn time limit');
    await expect(change).toContainText('1 h → 2 h');
    await change.getByRole('cell').last().click();
    const drawer = page.getByRole('dialog', { name: 'Changed Turn time limit' });
    await expect(drawer).toBeVisible();
    await expect(page).toHaveURL(/&entry=3$/);
    await expect(drawer.getByText('"value": 7200')).toBeHidden();
    await drawer.getByText('As recorded').click();
    await expect(drawer.getByText('"value": 7200')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(drawer).toBeHidden();
    await expect(page).toHaveURL(/&from=2026-11-01$/);

    const download = page.waitForEvent('download');
    const title = page.getByRole('heading', { level: 1 });
    const before = await page.getByRole('table').boundingBox();
    await page.getByRole('button', { name: 'Export' }).click();
    await page.getByRole('menuitem', { name: 'Export CSV' }).click();
    const file = await download;
    expect(file.suggestedFilename()).toMatch(/^audit-log-.*Z\.csv$/);
    await expect(page.getByRole('status').filter({ hasText: 'Exported 3 rows' })).toBeVisible();
    await expect(title).toBeVisible();
    // What an export says takes no room from the list.
    expect(await page.getByRole('table').boundingBox()).toEqual(before);
    const exported = asked.at(-1)!.searchParams;
    expect(exported.get('actor')).toBe('lead');
    expect(exported.get('limit')).toBe('100');
  });

  test('a link opens the same list with the same entry', async ({ page }) => {
    const asked: URL[] = [];
    await asAdministrator(page, asked);
    await page.goto('/admin/audit?category=settings&actor=lead&entry=3');
    await expect(page.getByRole('dialog', { name: 'Changed Turn time limit' })).toBeVisible();
    const alone = asked.find((url) => url.searchParams.get('limit') === '1');
    expect(alone?.searchParams.get('before')).toBe('4');
    await page.keyboard.press('Escape');
    await expect(page.getByRole('button', { name: 'Settings', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await expect(page.getByRole('button', { name: 'Remove the filter By' })).toBeVisible();
    await expect(page).toHaveURL(/\?category=settings&actor=lead$/);
  });

  test('nothing moves as the rows arrive, or as others take their place', async ({ page }) => {
    await asAdministrator(page, []);
    let answer = () => {};
    let held = new Promise<void>((resolve) => {
      answer = resolve;
    });
    await page.route('**/api/admin/agent/audit-log*', async (route) => {
      await held;
      return route.fallback();
    });
    /** Where the headings and the first row's cells are, in the outline or in the table. */
    const places = (table: string) =>
      page.locator(table).evaluate((element) =>
        [...element.querySelectorAll('thead th, tbody tr:first-child > *')].map((cell) => {
          const { x, y, width } = cell.getBoundingClientRect();
          return [x, y, width].map(Math.round);
        }),
      );
    await page.goto('/admin/audit');
    await expect(page.locator('[data-outline="admin:audit"]')).toBeVisible();
    const outlined = await places('[data-outline="admin:audit"] table');
    expect(outlined).toHaveLength(8);
    answer();
    await expect(page.getByText('Paused new work on runner-a')).toBeVisible();
    await expect(page.locator('[data-outline]')).toHaveCount(0);
    const drawn = await places('table[aria-label="Audit log"]');
    expect(drawn).toEqual(outlined);

    held = new Promise<void>((resolve) => {
      answer = resolve;
    });
    await page.getByRole('button', { name: 'Servers', exact: true }).click();
    await expect(page.getByRole('table', { name: 'Audit log' })).toHaveAttribute(
      'aria-busy',
      'true',
    );
    expect(await places('table[aria-label="Audit log"]')).toEqual(drawn);
    answer();
    await expect(page.getByRole('table', { name: 'Audit log' })).not.toHaveAttribute('aria-busy');
    expect(await places('table[aria-label="Audit log"]')).toEqual(drawn);
  });

  test('the controls are as tall as fields and buttons are in the rest of the app', async ({
    page,
  }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/audit?q=runner');
    await expect(page.getByText('Paused new work on runner-a')).toBeVisible();
    // Export, Search, five views, Filter and Refresh; then six filters.
    expect(await controlHeights(page)).toEqual(Array(15).fill(32));
  });
});

test.describe('beside the sidebar at 1,000px', () => {
  test.use({ viewport: { width: 1000, height: 760 } });

  test('every column is in view, and the search shows its whole hint', async ({ page }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/audit');
    await expect(page.getByText('Paused new work on runner-a')).toBeVisible();
    const cut = await page
      .getByRole('columnheader')
      .evaluateAll((heads) =>
        heads
          .filter((head) => head.getBoundingClientRect().right > window.innerWidth)
          .map((head) => head.textContent),
      );
    expect(cut).toEqual([]);
    await expect(page.getByRole('columnheader')).toHaveText(['What', 'By', 'Note', 'When']);
    const bar = page.getByRole('group', { name: 'Show', exact: true });
    const search = page.getByRole('searchbox', { name: 'Search' });
    const middle = async (part: Locator) => {
      const { y, height } = (await part.boundingBox())!;
      return y + height / 2;
    };
    // One line: the views are beside the search, with room for the whole hint in it.
    expect(Math.abs((await middle(bar)) - (await middle(search)))).toBeLessThan(2);
    expect(await hintRoom(search)).toBeGreaterThanOrEqual(0);
  });
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 404, height: 760 }, isMobile: true, hasTouch: true });

  test('every control is a touch-sized target', async ({ page }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/audit?q=runner&actor=lead&actors=all');
    await expect(page.getByRole('button', { name: 'Clear filters' })).toBeVisible();
    const heights = await controlHeights(page);
    expect(heights.length).toBeGreaterThan(15);
    expect(Math.min(...heights)).toBeGreaterThanOrEqual(44);
    // Filter and Refresh are an icon alone here.
    for (const name of [/^Filter/, 'Refresh']) {
      const button = await page.getByRole('button', { name }).boundingBox();
      expect(button!.width).toBeGreaterThanOrEqual(44);
    }
  });

  test('no field zooms the page as it takes the focus', async ({ page }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/audit?from=2026-11-01');
    await page.getByRole('button', { name: /^Filter/ }).click();
    await expect(filterPanel(page)).toBeFocused();
    // iOS does that where the text is smaller than 16px.
    const sizes = await page
      .locator('#agents-workspace input')
      .or(filterPanel(page).locator('input, .ui-input'))
      .evaluateAll((fields) => fields.map((field) => getComputedStyle(field).fontSize));
    // The search; then Kind, Action, By, On, Period, From, To and Automation.
    expect(sizes).toEqual(Array(9).fill('16px'));
  });

  test('Cancel of an export is a touch-sized target too', async ({ page }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/audit');
    await expect(page.getByText('Paused new work on runner-a')).toBeVisible();
    await page.route('**/api/admin/agent/audit-log*', () => {});
    await page.getByRole('button', { name: 'Export' }).tap();
    await page.getByRole('menuitem', { name: 'Export CSV' }).tap();
    const cancel = await page.getByRole('button', { name: 'Cancel' }).boundingBox();
    expect(cancel!.height).toBeGreaterThanOrEqual(44);
  });

  test('the log and an open change fit the screen', async ({ page }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/audit');
    await expect(page.getByRole('columnheader')).toHaveText(['What', 'When']);
    // Export stays beside the title, and who did it stands under what was done.
    const title = await page.getByRole('heading', { level: 1 }).boundingBox();
    const action = await page.getByRole('button', { name: 'Export' }).boundingBox();
    expect(action!.y).toBeLessThan(title!.y + title!.height);
    await expect(row(page, 'Changed Turn time limit').getByRole('rowheader')).toContainText('You');
    const sideways = () =>
      page.evaluate(() => {
        const workspace = document.getElementById('agents-workspace')!;
        return [document.documentElement, workspace].map(
          (element) => element.scrollWidth - element.clientWidth,
        );
      });
    expect(Math.max(...(await sideways()))).toBeLessThanOrEqual(0);

    await row(page, 'Changed Turn time limit').tap();
    const drawer = page.getByRole('dialog', { name: 'Changed Turn time limit' });
    await expect(drawer.getByText('2 h', { exact: true })).toBeVisible();
    await expect.poll(async () => (await drawer.boundingBox())!.x).toBe(0);
    expect((await drawer.boundingBox())!.width).toBe(404);
    expect(await drawer.evaluate((panel) => panel.scrollWidth - panel.clientWidth)).toBe(0);
    expect(Math.max(...(await sideways()))).toBeLessThanOrEqual(0);
  });
});
