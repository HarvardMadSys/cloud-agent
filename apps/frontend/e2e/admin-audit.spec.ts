import { type Page } from '@playwright/test';
import { hintRoom } from './hintRoom';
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
      changes: { agent_timeout_s: 7200, terminal_limit: 4 },
      old_values: { agent_timeout_s: 3600, terminal_limit: 4 },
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

/** The height of every field and button of the filter form, and of the row its tick box is in. */
const filterHeights = (page: Page) =>
  page
    .getByRole('search', { name: 'Filter the audit log' })
    .locator('[data-search-field], .ui-input, .ui-button, label:has(input[type="checkbox"])')
    .evaluateAll((controls) => controls.map((control) => control.getBoundingClientRect().height));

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

    await page.getByRole('textbox', { name: 'By' }).fill('lead');
    await page.getByLabel('From').fill('2026-11-01');
    await page.getByRole('searchbox', { name: 'Search' }).fill('runner');
    await page.getByRole('searchbox', { name: 'Search' }).press('Enter');

    await expect(page).toHaveURL(/\/admin\/audit\?q=runner&actor=lead&from=2026-11-01$/);
    await expect.poll(() => asked.at(-1)?.searchParams.get('actor')).toBe('lead');
    const last = asked.at(-1)!.searchParams;
    expect(last.get('q')).toBe('runner');
    expect(Date.parse(last.get('since') ?? '')).not.toBeNaN();

    await page.getByRole('button', { name: /Set Turn time limit/ }).click();
    const changed = page.getByRole('row', { name: /^Turn time limit/ });
    await expect(changed).toContainText('1 h');
    await expect(changed).toContainText('2 h');
    await expect(page.getByText('"agent_timeout_s": 7200')).toBeHidden();
    await page.getByText('Raw JSON').click();
    await expect(page.getByText('"agent_timeout_s": 7200')).toBeVisible();

    const download = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Export CSV' }).click();
    const file = await download;
    expect(file.suggestedFilename()).toMatch(/^audit-log-.*Z\.csv$/);
    await expect(page.getByRole('status').filter({ hasText: 'Exported 3 rows' })).toBeVisible();
    const exported = asked.at(-1)!.searchParams;
    expect(exported.get('actor')).toBe('lead');
    expect(exported.get('limit')).toBe('100');
  });

  test('the filters are as tall as fields and buttons are in the rest of the app', async ({
    page,
  }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/audit?q=runner');
    await expect(page.getByRole('button', { name: 'Clear filters' })).toBeVisible();
    // Search, Action, By, Acted on, From, To, Apply, Clear and the tick box's row.
    expect(await filterHeights(page)).toEqual(Array(9).fill(32));
  });
});

test.describe('beside the sidebar at 1,000px, where the log is wider than its box', () => {
  test.use({ viewport: { width: 1000, height: 760 } });

  test('the columns past the box fade, a button scrolls to them, and the search shows its hint', async ({
    page,
  }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/audit');
    const when = page.getByRole('columnheader', { name: 'When' });
    await expect(when).toBeAttached();
    const scroller = page.locator('table').locator('..');
    const inView = async () => {
      const box = (await scroller.boundingBox())!;
      const header = (await when.boundingBox())!;
      // A pixel of slack for the fractions of one a layout leaves.
      return header.x + header.width <= box.x + box.width + 1;
    };
    expect(await inView()).toBe(false);
    await expect(page.getByTestId('more-columns-fade')).toBeVisible();
    await page.getByRole('button', { name: 'Show the remaining columns' }).click();
    await expect.poll(inView).toBe(true);
    await expect(page.getByTestId('more-columns-fade')).toBeHidden();

    // The hint names every field the search covers, so it is read whole.
    const search = page.getByRole('searchbox', { name: 'Search' });
    expect(await hintRoom(search)).toBeGreaterThanOrEqual(0);
  });
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 404, height: 760 }, isMobile: true, hasTouch: true });

  test('every filter is a touch-sized target', async ({ page }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/audit?q=runner');
    await expect(page.getByRole('button', { name: 'Clear filters' })).toBeVisible();
    const kinds = page.getByRole('group', { name: 'Show', exact: true }).getByRole('button');
    const heights = [
      ...(await filterHeights(page)),
      ...(await kinds.evaluateAll((chips) =>
        chips.map((chip) => chip.getBoundingClientRect().height),
      )),
    ];
    expect(heights.length).toBeGreaterThan(9);
    expect(Math.min(...heights)).toBeGreaterThanOrEqual(44);
  });

  test('the filters and an open change fit the screen', async ({ page }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/audit');
    await page.getByRole('button', { name: /Set Turn time limit/ }).click();
    const changed = page.getByRole('row', { name: /^Turn time limit/ });
    await expect(changed).toBeVisible();

    const overflow = await page.evaluate(() => {
      const workspace = document.getElementById('agents-workspace')!;
      const form = document.querySelector('form[role="search"]')!.getBoundingClientRect();
      const [log, changes] = document.querySelectorAll('table');
      const box = log.parentElement!;
      return {
        page: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        workspace: workspace.scrollWidth - workspace.clientWidth,
        formRight: form.right - window.innerWidth,
        boxRight: box.getBoundingClientRect().right - window.innerWidth,
        fade: !!document.querySelector('[data-testid="more-columns-fade"]'),
        logScrolls: box.scrollWidth > box.clientWidth,
        changesLeft: changes.getBoundingClientRect().left,
        changesRight: changes.getBoundingClientRect().right - box.getBoundingClientRect().right,
      };
    });
    expect(overflow.page).toBeLessThanOrEqual(0);
    expect(overflow.workspace).toBeLessThanOrEqual(0);
    expect(overflow.formRight).toBeLessThanOrEqual(0);
    expect(overflow.boxRight).toBeLessThanOrEqual(0);
    expect(overflow.logScrolls).toBe(true);
    expect(overflow.fade).toBe(true);
    expect(overflow.changesLeft).toBeGreaterThanOrEqual(0);
    expect(overflow.changesRight).toBeLessThanOrEqual(0);
  });
});
