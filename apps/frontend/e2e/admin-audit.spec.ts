import { type Locator, type Page } from '@playwright/test';
import { configurationOf } from '../src/test/settings';
import { account, step, watchShifts } from './adminPages';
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

async function asAdministrator(page: Page, asked: URL[], entries: object[] = ENTRIES) {
  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({
      json: {
        id: '01LEAD',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    }),
  );
  await page.route('**/api/admin/agent/configuration', (route) =>
    route.fulfill({ json: configurationOf() }),
  );
  await page.route('**/api/admin/agent/audit-log?*', (route) => {
    asked.push(new URL(route.request().url()));
    route.fulfill({
      json: { entries, next_before: null, write_failures: { count: 0, latest_at: null } },
    });
  });
  await page.route('**/api/admin/agent/audit-log', (route) => {
    asked.push(new URL(route.request().url()));
    route.fulfill({
      json: { entries, next_before: null, write_failures: { count: 0, latest_at: null } },
    });
  });
}

/** Holds the answers of `pattern` back until what it gives is called. */
async function hold(page: Page, pattern: string): Promise<() => void> {
  let answer = () => {};
  const until = new Promise<void>((resolve) => (answer = resolve));
  await page.route(pattern, async (route) => {
    await until;
    return route.fallback();
  });
  return answer;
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
    await expect(page.getByText(/Stale: still in progress, no update for \d+d/)).toBeVisible();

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
    const change = row(page, 'Changed Longest turn');
    await expect(change).toContainText('1 hour → 2 hours');
    await change.getByRole('cell').last().click();
    const drawer = page.getByRole('dialog', { name: 'Changed Longest turn' });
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

  test('Back closes an open entry and stays on the list, and closing it leaves none behind', async ({
    page,
  }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/usage');
    await page.goto('/admin/audit?category=servers');
    const drawer = page.getByRole('dialog');
    const list = /\/admin\/audit\?category=servers$/;
    const change = row(page, 'Changed Longest turn');
    const opener = change.getByRole('button', { name: 'Changed Longest turn' });
    const entries = () => page.evaluate(() => window.history.length);

    // Pressed beside its name, and given back to it.
    await change.getByRole('cell').last().click();
    await expect(page).toHaveURL(/entry=3$/);
    const opened = await entries();
    await page.keyboard.press('j');
    await page.keyboard.press('j');
    await expect(page).toHaveURL(/entry=1$/);
    await page.keyboard.press('k');
    await page.keyboard.press('k');
    await expect(page).toHaveURL(/entry=3$/);
    expect(await entries()).toBe(opened);
    await page.goBack();
    await expect(drawer).toBeHidden();
    await expect(page).toHaveURL(list);
    await expect(opener).toBeFocused();
    await page.goForward();
    await expect(page.getByRole('dialog', { name: 'Changed Longest turn' })).toBeVisible();
    // After a reload too, the drawer's entry is one to go back past.
    await page.reload();
    await expect(drawer).toBeVisible();

    for (const close of [
      () => page.keyboard.press('Escape'),
      () => drawer.getByRole('button', { name: 'Close' }).click(),
    ]) {
      await close();
      await expect(drawer).toBeHidden();
      await expect(page).toHaveURL(list);
      await opener.press('Enter');
      await expect(drawer).toBeVisible();
      await expect(page).toHaveURL(/entry=3$/);
      expect(await entries()).toBe(opened);
    }
    await page.keyboard.press('Escape');
    await expect(page).toHaveURL(list);
    await expect(opener).toBeFocused();
    await page.goBack();
    await expect(page).toHaveURL(/\/admin\/usage/);
  });

  test('closing an entry leaves none behind, also when the router’s own read ends after it was opened again', async ({
    page,
  }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/audit?category=servers');
    const drawer = page.getByRole('dialog');
    const list = /\/admin\/audit\?category=servers$/;
    const opener = page.getByRole('button', { name: 'Changed Longest turn' });
    const entries = () => page.evaluate(() => window.history.length);
    await opener.click();
    await expect(page).toHaveURL(/entry=3$/);
    const opened = await entries();
    await page.reload();
    await expect(drawer).toBeVisible();

    // After a reload the router asks for the list's page as the drawer closes over it.
    const { promise: held, resolve: answer } = Promise.withResolvers<void>();
    const isRouters = (url: URL) => url.pathname === '/admin/audit' && url.searchParams.has('_rsc');
    await page.route(isRouters, async (route) => {
      await held;
      await route.fallback();
    });
    const asked = page.waitForRequest((request) => isRouters(new URL(request.url())));
    await page.keyboard.press('Escape');
    await expect(page).toHaveURL(list);
    await asked;
    await opener.press('Enter');
    await expect(page).toHaveURL(/entry=3$/);
    // The router writes the entry anew once it has the answer, without this mark.
    const marked = () => page.evaluate(() => 'marked' in window.history.state);
    await page.evaluate(() =>
      window.history.replaceState({ ...window.history.state, marked: true }, ''),
    );
    answer();
    await expect.poll(marked).toBe(false);

    await page.keyboard.press('Escape');
    await expect(drawer).toBeHidden();
    await expect(page).toHaveURL(list);
    await opener.press('Enter');
    await expect(page).toHaveURL(/entry=3$/);
    expect(await entries()).toBe(opened);
  });

  test('a long note takes two lines of its row, and all of it is in the drawer', async ({
    page,
  }) => {
    const reason = 'A long note about it. '.repeat(32).trim();
    await asAdministrator(page, [], [entry(3, { reason }), entry(2, { reason: 'Short' })]);
    await page.goto('/admin/audit');
    const long = row(page, 'Paused new work').first();
    await expect(long).toBeVisible();
    expect((await long.boundingBox())!.height).toBeLessThan(70);
    await long.getByRole('button', { name: 'Paused new work' }).click();
    await expect(page.getByRole('dialog').getByText(reason)).toBeVisible();
  });

  test('a link opens the same list with the same entry', async ({ page }) => {
    const asked: URL[] = [];
    await asAdministrator(page, asked);
    await page.goto('/admin/audit?category=settings&actor=lead&entry=3');
    await expect(page.getByRole('dialog', { name: 'Changed Longest turn' })).toBeVisible();
    const alone = asked.find((url) => url.searchParams.get('limit') === '1');
    expect(alone?.searchParams.get('before')).toBe('4');
    // The entry is read by itself, and may be there before the row that the focus goes back to.
    await expect(page.locator('[data-row="3"]')).toBeAttached();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('button', { name: 'Settings', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await expect(page.getByRole('button', { name: 'Remove the filter By' })).toBeVisible();
    await expect(page).toHaveURL(/\?category=settings&actor=lead$/);
    await expect(page.getByRole('button', { name: 'Changed Longest turn' })).toBeFocused();
  });

  test('an entry closed before its list has come leaves the focus on the heading', async ({
    page,
  }) => {
    await asAdministrator(page, []);
    let release = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    await page.route('**/api/admin/agent/audit-log?*', async (route) => {
      if (new URL(route.request().url()).searchParams.get('limit') !== '1') await held;
      await route.fallback();
    });
    await page.goto('/admin/audit?category=settings&entry=3');
    await expect(page.getByRole('dialog', { name: 'Changed Longest turn' })).toBeVisible();
    await expect(page.locator('[data-row]')).toHaveCount(0);
    await page.keyboard.press('Escape');
    const heading = page.getByRole('heading', { name: 'Audit log', level: 1 });
    await expect(heading).toBeFocused();
    release();
    await expect(page.getByRole('button', { name: 'Changed Longest turn' })).toBeVisible();
    await expect(heading).toBeFocused();
  });

  test('Clear filters leaves the account of a link, which its cross ends and Back returns to', async ({
    page,
  }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/usage');
    await page.goto('/admin/audit?user=01KIT&actors=all&q=runner');
    const scope = page.getByRole('button', { name: 'Remove the filter Only about' });
    const automation = page.getByRole('button', { name: 'Remove the filter Automation' });
    const clear = page.getByRole('button', { name: 'Clear filters' });
    await clear.click();
    await expect(page).toHaveURL(/\?user=01KIT&actors=all$/);
    await expect(automation).toBeVisible();
    await expect(clear).toBeHidden();
    await scope.click();
    await expect(page).toHaveURL(/\/admin\/audit\?actors=all$/);
    await expect(scope).toBeHidden();
    await page.goBack();
    await expect(page).toHaveURL(/\?user=01KIT&actors=all$/);
    await expect(scope).toBeVisible();
    await expect(automation).toBeVisible();
    await page.goBack();
    await expect(page).toHaveURL(/\/admin\/usage/);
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

  test('nothing moves as the names of keys and accounts arrive', async ({ page }) => {
    const about = (id: number, key: string) =>
      entry(id, {
        action: 'agent.compute.connection.create',
        target_type: 'compute_connection',
        target_id: key,
        details: { connection_id: key },
      });
    await asAdministrator(page, [], [about(3, 'conn-lab'), about(2, 'conn-old'), entry(1)]);
    let answer = () => {};
    const held = new Promise<void>((resolve) => (answer = resolve));
    await page.route('**/api/admin/agent/compute-connections', async (route) => {
      await held;
      const lab = { id: 'conn-lab', name: 'Lab key', provider_id: 'existing_ssh' };
      return route.fulfill({ json: { connections: [lab] } });
    });
    await page.goto('/admin/audit');
    const rows = page.locator('[data-row]');
    await expect(rows).toHaveCount(3);
    const tops = () =>
      rows.evaluateAll((all) => all.map((row) => Math.round(row.getBoundingClientRect().top)));
    await expect(rows.first()).toContainText('Added the cloud account or SSH key conn-lab');
    const before = await tops();
    answer();
    await expect(page.getByRole('button', { name: 'Added the SSH key Lab key' })).toBeVisible();
    await expect(rows.nth(1)).toContainText('conn-old (removed)');
    expect(await tops()).toEqual(before);
    // Whole in the entry, where the row has no room for it.
    await rows.nth(1).getByRole('button').first().click();
    await expect(
      page.getByRole('dialog', { name: 'Added the cloud account or SSH key conn-old (removed)' }),
    ).toBeVisible();
  });

  test('no row grows as the names of settings arrive', async ({ page }) => {
    const save = (id: number, target_id: string, changes: Record<string, unknown>) =>
      entry(id, {
        action: target_id === 'application' ? 'agent.settings.update' : 'agent.host_settings.set',
        category: 'settings',
        target_type: 'setting',
        target_id,
        details: { changes },
      });
    const from = (previous: unknown, value: unknown) => ({ previous, value });
    await asAdministrator(
      page,
      [],
      [
        save(4, 'application', { 'turns.max_queued_per_user': from(5, 50) }),
        save(3, 'host_defaults', { agent_timeout_s: from(3600, 7200) }),
        save(2, 'host_defaults', { agent_timeout_s: from(3600, 7200), terminal_limit: from(3, 4) }),
        entry(1),
      ],
    );
    const answer = await hold(page, '**/api/admin/agent/configuration');
    // Where the longest of these names takes two lines.
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/admin/audit');
    const rows = page.locator('[data-row]');
    await expect(rows).toHaveCount(4);
    await expect(rows.first().locator('.ui-bone').first()).toBeVisible();
    const places = () =>
      rows.evaluateAll((all) =>
        all.map((row) => {
          const { top, height } = row.getBoundingClientRect();
          return [top, height].map(Math.round);
        }),
      );
    const before = await places();
    answer();
    await expect(rows.nth(1)).toContainText('Changed Longest turn');
    await expect(page.locator('[data-row] .ui-bone')).toHaveCount(0);
    expect(await places()).toEqual(before);
  });

  for (const width of [1024, 390])
    test(`a long name of a setting ends in its column at ${width}px, and is whole on hover and in the drawer`, async ({
      page,
    }) => {
      const label = 'Domains that need no approval';
      const { pages } = configurationOf();
      const settings = pages.flatMap(({ groups }) => groups.flatMap((group) => group.settings));
      const { key } = settings.find((one) => one.label === label)!;
      const changes = { [key]: { previous: [], value: ['example.test'] } };
      const saved = entry(2, {
        action: 'agent.settings.update',
        category: 'settings',
        target_type: 'setting',
        target_id: 'application',
        details: { changes },
      });
      await page.setViewportSize({ width, height: 844 });
      await asAdministrator(page, [], [saved, entry(1)]);
      await page.goto('/admin/audit');
      const name = page.getByRole('button', { name: `Changed ${label}`, exact: true });
      await expect(name).toBeVisible();
      const over = await name.evaluate((button) => {
        const cell = button.closest('td, th')!;
        const end =
          cell.getBoundingClientRect().right - parseFloat(getComputedStyle(cell).paddingRight);
        return button.getBoundingClientRect().right - end;
      });
      expect(over).toBeLessThanOrEqual(0);
      await expect(name.locator('[title]')).toHaveAttribute('title', `Changed ${label}`);
      await name.click();
      const drawer = page.getByRole('dialog', { name: `Changed ${label}` });
      const heading = drawer.getByRole('heading', { name: `Changed ${label}` });
      expect(await heading.evaluate((one) => one.scrollWidth - one.clientWidth)).toBe(0);
    });

  for (const late of ['audit-log', 'compute-connections'] as const) {
    test(`nothing in the drawer of a link moves as its ${late} arrives`, async ({ page }) => {
      const made = (key: string) => ({
        action: 'agent.compute.connection.create',
        target_type: 'compute_connection',
        target_id: key,
        details: { connection_id: key },
      });
      // With names that take a second line of the head.
      const linked = {
        'audit-log': entry(3, made('conn-of-the-imaging-laboratory-on-the-second-floor')),
        'compute-connections': entry(3, made('conn-lab')),
      }[late];
      await asAdministrator(page, [], [linked]);
      const name = 'The key of the imaging laboratory on the second floor';
      await page.route('**/api/admin/agent/compute-connections', (route) =>
        route.fulfill({
          json: { connections: [{ id: 'conn-lab', name, provider_id: 'existing_ssh' }] },
        }),
      );
      await watchShifts(page);
      const answer = await hold(page, `**/api/admin/agent/${late}*`);
      await page.goto('/admin/audit?entry=3');
      const drawer = page.getByRole('dialog');
      await expect(drawer).toBeVisible();
      await step(page, 'answer');
      answer();
      await expect(drawer.getByText('As recorded')).toBeVisible();
      await expect(drawer.locator('.ui-bone')).toHaveCount(0);
      await step(page, 'end');
      const moved = await page.evaluate(() =>
        window.layoutShifts.filter(({ after }) => after === 'answer').flatMap((one) => one.moved),
      );
      expect(moved).toEqual([]);
    });
  }

  test('nothing in an entry moves as the email of a person arrives', async ({ page }) => {
    await asAdministrator(page, [], [entry(1, { actor_label: null })]);
    let answer = () => {};
    const held = new Promise<void>((resolve) => (answer = resolve));
    await page.route('**/api/v1/admin/accounts/lookup?*', async (route) => {
      await held;
      return route.fulfill({ json: { accounts: [{ ...account(0), id: '01LEAD' }] } });
    });
    await page.goto('/admin/audit');
    await page.locator('[data-row="1"]').getByRole('button').first().click();
    const drawer = page.getByRole('dialog');
    await settled(drawer);
    const facts = () =>
      drawer
        .locator('dt')
        .evaluateAll((all) => all.map((fact) => Math.round(fact.getBoundingClientRect().top)));
    const by = drawer.locator('dd').filter({ has: page.locator('[data-initial]') });
    await expect(by.locator('.ui-bone')).toBeVisible();
    const before = await facts();
    answer();
    await expect(by.locator('.ui-bone')).toHaveCount(0);
    await expect(by).toContainText('Researcher 0 researcher-0@example.test');
    expect(await facts()).toEqual(before);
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

  test('a time with its year stays in its column', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 760 });
    await asAdministrator(page, [], [entry(1, { created_at: '2020-12-28T12:00:00Z' })]);
    await page.goto('/admin/audit');
    const time = page.locator('[data-row] time');
    await expect(time).toHaveText(/^28 Dec 2020, /);
    const room = await time.evaluate((shown) => {
      const [text, cell] = [shown, shown.closest('td')!].map((one) => one.getBoundingClientRect());
      return Math.min(text.left - cell.left, cell.right - text.right);
    });
    expect(room).toBeGreaterThanOrEqual(0);
  });

  test('names and links in a row and in an entry have a finger’s reach', async ({ page }) => {
    const account = (over: object = {}) => ({ subject_label: 'kit@example.test', ...over });
    await asAdministrator(
      page,
      [],
      [
        entry(9, { actor_type: 'user', reason: 'Asked for' }),
        entry(8, {
          ...account({ action: 'agent.local_account.approve', target_user_id: '01KIT' }),
          target_type: 'account',
          target_id: '01KIT',
        }),
        entry(7, {
          actor_type: 'named_token',
          actor_id: 'token:t1',
          actor_token: { id: 't1', name: 'deploy', owner_account_id: '01LEAD' },
        }),
      ],
    );
    await page.goto('/admin/audit');
    const table = page.getByRole('table', { name: 'Audit log' });
    await expect(table.getByRole('row')).toHaveCount(4);
    /** How far up and down from its middle a press still reaches each control. */
    const reaches = (scope: Locator) =>
      scope.evaluateAll((controls) =>
        controls.map((control) => {
          control.scrollIntoView({ block: 'center' });
          const { x, y, width, height } = control.getBoundingClientRect();
          let reached = 0;
          for (let at = Math.floor(y); at < y + height; at += 1)
            if (control.contains(document.elementFromPoint(x + width / 2, at))) reached += 1;
          return reached;
        }),
      );
    const names = table.locator('th span > :is(a, button):not([data-row-opener])');
    const listed = await reaches(names);
    expect(listed.length).toBeGreaterThanOrEqual(3);
    expect(Math.min(...listed)).toBeGreaterThanOrEqual(44);
    // Of the line a row's name has, a press on the text is still its own.
    expect(Math.min(...(await reaches(table.locator('[data-row-opener]'))))).toBeGreaterThanOrEqual(
      14,
    );
    for (const line of await table.getByRole('row').all())
      expect((await line.boundingBox())!.height).toBeLessThan(100);

    await row(page, /^Approved/)
      .getByRole('cell')
      .last()
      .tap();
    const drawer = page.getByRole('dialog');
    await settled(drawer);
    const links = drawer.locator('dd :is(a, button)');
    expect(await links.count()).toBeGreaterThanOrEqual(4);
    expect(Math.min(...(await reaches(links)))).toBeGreaterThanOrEqual(44);
  });

  test('nothing in an entry moves as its server turns out to have a page', async ({ page }) => {
    await asAdministrator(page, []);
    await page.route('**/api/admin/agent/servers', (route) =>
      route.fulfill({
        json: { allocations: [], hosts: [{ host: 'runner-a', allocation_id: null }] },
      }),
    );
    const answer = await hold(page, '**/api/admin/agent/servers');
    await page.goto('/admin/audit?entry=1');
    const drawer = page.getByRole('dialog', { name: 'Paused new work on runner-a' });
    await expect(drawer).toBeVisible();
    const places = () =>
      drawer.locator('dt, dd > *').evaluateAll((all) =>
        all.map((element) => {
          const { y, height } = element.getBoundingClientRect();
          return [y, height].map(Math.round);
        }),
      );
    const before = await places();
    answer();
    await expect(drawer.getByRole('link', { name: 'Server runner-a' })).toBeVisible();
    expect(await places()).toEqual(before);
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
    await expect(row(page, 'Changed Longest turn').getByRole('rowheader')).toContainText('You');
    const sideways = () =>
      page.evaluate(() => {
        const workspace = document.getElementById('agents-workspace')!;
        return [document.documentElement, workspace].map(
          (element) => element.scrollWidth - element.clientWidth,
        );
      });
    expect(Math.max(...(await sideways()))).toBeLessThanOrEqual(0);

    await row(page, 'Changed Longest turn').tap();
    const drawer = page.getByRole('dialog', { name: 'Changed Longest turn' });
    await expect(drawer.getByText('2 hours', { exact: true })).toBeVisible();
    await expect.poll(async () => (await drawer.boundingBox())!.x).toBe(0);
    expect((await drawer.boundingBox())!.width).toBe(404);
    expect(await drawer.evaluate((panel) => panel.scrollWidth - panel.clientWidth)).toBe(0);
    expect(Math.max(...(await sideways()))).toBeLessThanOrEqual(0);
  });
});
