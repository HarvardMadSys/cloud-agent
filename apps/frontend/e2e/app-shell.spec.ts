import { type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Tasks, Admin and My settings share one shell. Only a browser lays it out, so
// the places of the app's name, the task list's toggle and the account menu
// are measured here in each area, at a laptop's width and at a phone's. Beside
// an open list there is no header: the list's top row holds the name and the
// toggle, and its last row the account. A slim header holds them while the
// list is folded and at a phone's width.

const AREAS = [
  ['Tasks', '/'],
  ['Admin', '/admin'],
  ['My settings', '/settings/keyboard-shortcuts'],
] as const;

async function state(page: Page) {
  return (await page.request.get('/__fixture/state')).json();
}

async function asAdministrator(page: Page) {
  // Admin opens on its Overview, whose cards read nothing this spec checks.
  await page.route('**/api/admin/**', (route) =>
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
  await page.route('**/api/v1/admin/accounts?*', (route) =>
    route.fulfill({ json: { accounts: [], total: 0, counts: {} } }),
  );
}

const account = (page: Page) => page.getByRole('button', { name: /^Account menu/ });
const toggle = (page: Page) => page.locator('#agents-sidebar-toggle');
/** Where the page starts, from the window's top. */
const pageTop = (page: Page) =>
  page
    .locator('#agents-workspace')
    .evaluate((main) => Math.round(main.getBoundingClientRect().top));

/** Where the shell's controls are, and which of the list, its rail and the header holds them. */
async function shell(page: Page) {
  await expect(toggle(page)).toBeVisible();
  await expect(account(page)).toBeVisible();
  return page.evaluate(() => {
    const place = (element: Element) => {
      const box = element.getBoundingClientRect();
      return { x: Math.round(box.x), y: Math.round(box.y) };
    };
    // The shell's header, not a page's own inside the workspace.
    const header = [...document.querySelectorAll('header')].find(
      (candidate) => !candidate.closest('main'),
    );
    const list = document.getElementById('agents-sidebar');
    const rail = document.getElementById('agents-rail');
    const shown = (element: Element) => element.getClientRects().length > 0;
    const toggle = document.getElementById('agents-sidebar-toggle')!;
    const account = [...document.querySelectorAll('button[aria-haspopup="menu"]')].find((button) =>
      button.getAttribute('aria-label')?.startsWith('Account menu'),
    )!;
    // The app's name: the first link to the tasks' home that is on screen.
    const brand = [...document.querySelectorAll('a[href="/"]')].filter(shown)[0];
    const holder = (element: Element) =>
      list?.contains(element)
        ? 'list'
        : rail?.contains(element)
          ? 'rail'
          : header?.contains(element)
            ? 'header'
            : 'page';
    return {
      header: header ? Math.round(header.getBoundingClientRect().height) : 0,
      brand: { ...place(brand), in: holder(brand), name: brand.textContent },
      toggle: { ...place(toggle), in: holder(toggle) },
      account: { ...place(account), in: holder(account) },
    };
  });
}

/** What the account menu marks as the current area. */
async function markedArea(page: Page) {
  await account(page).click();
  const menu = page.getByRole('menu', { name: 'Account menu' });
  await expect(menu).toBeVisible();
  const marked = await menu
    .locator('[role="menuitem"][aria-current]')
    .evaluateAll((items) => items.map((item) => item.textContent));
  await page.keyboard.press('Escape');
  await expect(menu).toBeHidden();
  return marked;
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ page }) => {
  expect((await state(page)).unknown).toEqual([]);
});

test.describe('at a laptop width', () => {
  test.use({ viewport: { width: 884, height: 685 } });

  test('Admin and Settings keep the name, the toggle and the account menu where Tasks has them, with no header', async ({
    page,
  }) => {
    await asAdministrator(page);
    const seen = [];
    const marked = [];
    for (const [, route] of AREAS) {
      await page.goto(route);
      seen.push(await shell(page));
      marked.push(await markedArea(page));
    }
    const [tasks, admin, settings] = seen;
    // The open list holds all three on Tasks, and the page starts at the window's top.
    expect(tasks.header).toBe(0);
    expect(tasks.brand.in).toBe('list');
    expect(tasks.toggle.in).toBe('list');
    expect(tasks.account.in).toBe('list');
    expect(await pageTop(page)).toBe(0);
    // On Admin the list is the same list, in the same places. Settings'
    // navigation takes the list's place and holds them there too.
    expect(admin).toEqual(tasks);
    expect(settings).toEqual(tasks);
    // The account menu says which area this is; on the tasks it marks none.
    expect(marked).toEqual([[], ['Admin'], ['My settings']]);
  });

  test('the folded list leaves a rail with the toggle, New task and the account menu, and no header', async ({
    page,
  }) => {
    await asAdministrator(page);
    await page.goto('/');
    const open = await shell(page);

    await toggle(page).click();
    await expect(page.locator('#agents-sidebar')).toHaveCount(0);
    const rail = page.locator('#agents-rail');
    await expect(rail).toBeVisible();
    const folded = await shell(page);
    expect(folded.header).toBe(0);
    expect(folded.toggle.in).toBe('rail');
    expect(folded.account.in).toBe('rail');
    // The way back to the tasks is New task, under the toggle.
    expect(folded.brand.in).toBe('rail');
    await expect(rail.getByRole('link', { name: 'New task', exact: true })).toHaveAttribute(
      'href',
      '/',
    );
    // The toggle stays on the row it was on.
    expect(Math.abs(folded.toggle.y - open.toggle.y)).toBeLessThanOrEqual(1);
    // Nothing else is in the rail: the areas and Status are in the account menu.
    await expect(rail.getByRole('link')).toHaveCount(1);
    await expect(rail.getByRole('button')).toHaveCount(2);
    // The rail is 48px wide, as tall as the window, and the page starts at
    // the window's top beside it.
    const box = (await rail.boundingBox())!;
    expect([box.x, box.y, box.width, box.height]).toEqual([0, 0, 48, 685]);
    expect(await pageTop(page)).toBe(0);
    expect(
      await page
        .locator('#agents-workspace')
        .evaluate((main) => Math.round(main.getBoundingClientRect().left)),
    ).toBe(48);

    // Folded, every area has the same rail.
    for (const [, route] of AREAS.slice(1)) {
      await page.goto(route);
      expect(await shell(page)).toEqual(folded);
    }

    await toggle(page).click();
    await expect(page.locator('#agents-sidebar')).toBeVisible();
    // The rail gives its width back as the list opens.
    await expect(rail).toHaveCount(0);
    expect(await pageTop(page)).toBe(0);
  });

  test('an administrator moves between Tasks, Admin and My settings in two clicks', async ({
    page,
  }) => {
    await asAdministrator(page);
    await page.goto('/');
    const menu = page.getByRole('menu', { name: 'Account menu' });

    await account(page).click();
    await menu.getByRole('menuitem', { name: 'Admin', exact: true }).click();
    await expect(page).toHaveURL(/\/admin$/);
    await expect(page.getByRole('navigation', { name: 'Admin sections' })).toBeVisible();

    await account(page).click();
    await menu.getByRole('menuitem', { name: 'My settings', exact: true }).click();
    await expect(page).toHaveURL(/\/settings\/my-settings$/);

    await account(page).click();
    await menu.getByRole('menuitem', { name: 'Admin', exact: true }).click();
    await expect(page).toHaveURL(/\/admin$/);

    // One click back to the tasks: the app's name, or Back to tasks under it.
    // The admin sections stand where the task list was.
    const list = page.locator('#agents-sidebar');
    await expect(list.getByRole('link', { name: 'Back to tasks', exact: true })).toHaveAttribute(
      'href',
      '/',
    );
    await list.locator('a[href="/"]').first().click();
    await expect(page).toHaveURL(/\/$/);
    await expect(page.getByRole('navigation', { name: 'Admin sections' })).toHaveCount(0);
  });

  test('an account that is not an administrator is offered no Admin', async ({ page }) => {
    await page.goto('/');
    await account(page).click();
    const menu = page.getByRole('menu', { name: 'Account menu' });
    await expect(menu.getByRole('menuitem', { name: 'My settings', exact: true })).toBeVisible();
    await expect(menu.getByRole('menuitem', { name: 'Admin', exact: true })).toHaveCount(0);
  });
});

test.describe('at a phone width', () => {
  test.use({ viewport: { width: 404, height: 685 } });

  test('every area keeps the toggle, the name and the account menu in one header row', async ({
    page,
  }) => {
    await asAdministrator(page);
    const seen = [];
    const marked = [];
    for (const [, route] of AREAS) {
      await page.goto(route);
      seen.push(await shell(page));
      marked.push(await markedArea(page));
    }
    const [tasks] = seen;
    expect(tasks.header).toBe(52);
    expect(tasks.toggle.in).toBe('header');
    expect(tasks.brand.in).toBe('header');
    expect(tasks.account.in).toBe('header');
    for (const area of seen) expect(area).toEqual(tasks);
    expect(marked).toEqual([[], ['Admin'], ['My settings']]);

    // The open drawer is under the header, which keeps the name and the
    // toggle; the drawer has no second name, and holds the account row.
    await page.goto('/');
    await toggle(page).click();
    const drawer = page.locator('#agents-sidebar');
    await expect(drawer).toBeVisible();
    const open = await shell(page);
    expect(open.toggle).toEqual(tasks.toggle);
    expect(open.brand).toEqual(tasks.brand);
    expect(open.account.in).toBe('list');
    expect((await drawer.boundingBox())!.y).toBe(52);
    await expect(drawer.getByRole('link').first()).toHaveAccessibleName('New task');
  });
});

test.describe('at the narrowest width', () => {
  test.use({ viewport: { width: 320, height: 685 } });

  test('the header fits the toggle, the name and the account menu without scrolling', async ({
    page,
  }) => {
    await asAdministrator(page);
    await page.goto('/settings/keyboard-shortcuts');
    const header = (await page.getByRole('banner').boundingBox())!;
    expect(header.width).toBe(320);
    for (const control of [toggle(page), account(page), page.locator('header a[href="/"]')]) {
      const box = (await control.boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(320);
      expect(box.y).toBeGreaterThanOrEqual(header.y);
      expect(box.y + box.height).toBeLessThanOrEqual(header.y + header.height);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
    expect(await page.evaluate(() => window.scrollY)).toBe(0);
  });
});
