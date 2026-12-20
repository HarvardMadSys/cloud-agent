import { type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Tasks, Admin and My settings share one shell. Only a browser lays it out, so
// the places of the task list's toggle, the account menu and the area switch
// are measured here in each area, at a laptop's width and at a phone's.

const AREAS = [
  ['Tasks', '/'],
  ['Admin', '/admin/users'],
  ['My settings', '/settings/keyboard-shortcuts'],
] as const;

async function state(page: Page) {
  return (await page.request.get('/__fixture/state')).json();
}

async function asAdministrator(page: Page) {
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

/** Where the shell's controls are, and what the switch says. */
async function shell(page: Page, area: string) {
  const current = page
    .getByRole('navigation', { name: 'Product navigation' })
    .getByRole('link', { name: area, exact: true });
  await expect(current).toHaveAttribute('aria-current', /^(page|true)$/);
  await expect(page.locator('#agents-sidebar-toggle')).toBeVisible();
  await expect(page.getByRole('button', { name: /^Account menu/ })).toBeVisible();
  return page.evaluate(() => {
    const place = (element: Element) => {
      const box = element.getBoundingClientRect();
      return { x: Math.round(box.x), y: Math.round(box.y) };
    };
    const header = document
      .querySelector('nav[aria-label="Product navigation"]')!
      .closest('header')!;
    const toggle = document.getElementById('agents-sidebar-toggle')!;
    const account = [...document.querySelectorAll('button[aria-haspopup="menu"]')].find((button) =>
      button.getAttribute('aria-label')?.startsWith('Account menu'),
    )!;
    const list = document.getElementById('agents-sidebar');
    return {
      toggle: { ...place(toggle), inList: Boolean(list?.contains(toggle)) },
      account: { ...place(account), inHeader: header.contains(account) },
      areas: [...header.querySelectorAll('nav a')].map((link) => ({
        name: link.textContent,
        x: Math.round(link.getBoundingClientRect().x),
        current: link.getAttribute('aria-current'),
      })),
    };
  });
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ page }) => {
  expect((await state(page)).unknown).toEqual([]);
});

test.describe('at a laptop width', () => {
  test.use({ viewport: { width: 884, height: 685 } });

  test('Admin and Settings keep the toggle and the account menu where Tasks has them', async ({
    page,
  }) => {
    await asAdministrator(page);
    const seen = [];
    for (const [area, route] of AREAS) {
      await page.goto(route);
      seen.push(await shell(page, area));
    }
    const [tasks, admin, settings] = seen;
    // The open list holds both controls on Tasks, and on Admin in the same places.
    expect(tasks.toggle.inList).toBe(true);
    expect(tasks.account.inHeader).toBe(false);
    expect(admin.toggle).toEqual(tasks.toggle);
    expect(admin.account).toEqual(tasks.account);
    // Settings' navigation takes the list's place and holds them there too.
    expect(settings.toggle).toEqual(tasks.toggle);
    expect(settings.account).toEqual(tasks.account);
    // The switch keeps its items in place and lights the area each page is in.
    for (const [index, [area]] of AREAS.entries()) {
      const { areas } = seen[index];
      expect(areas.map(({ name, x }) => ({ name, x }))).toEqual(
        tasks.areas.map(({ name, x }) => ({ name, x })),
      );
      expect(areas.filter(({ current }) => current).map(({ name }) => name)).toEqual([area]);
    }
  });
});

test.describe('at a phone width', () => {
  test.use({ viewport: { width: 404, height: 685 } });

  test('every area keeps the toggle, the account menu and the switch in one header row', async ({
    page,
  }) => {
    await asAdministrator(page);
    const seen = [];
    for (const [area, route] of AREAS) {
      await page.goto(route);
      seen.push(await shell(page, area));
      // The switch shares the brand's row rather than taking one of its own.
      const brand = await page.locator('header a[href="/"]').first().boundingBox();
      const nav = await page.getByRole('navigation', { name: 'Product navigation' }).boundingBox();
      expect(Math.abs(brand!.y + brand!.height / 2 - (nav!.y + nav!.height / 2))).toBeLessThan(2);
    }
    const [tasks] = seen;
    expect(tasks.toggle.inList).toBe(false);
    expect(tasks.account.inHeader).toBe(true);
    for (const area of seen) {
      expect(area.toggle).toEqual(tasks.toggle);
      expect(area.account).toEqual(tasks.account);
      expect(area.areas.map(({ x }) => x)).toEqual(tasks.areas.map(({ x }) => x));
    }
  });
});

test.describe('at the narrowest width', () => {
  test.use({ viewport: { width: 320, height: 685 } });

  test('the switch shows the current area in My settings for an administrator', async ({
    page,
  }) => {
    await asAdministrator(page);
    await page.goto('/settings/keyboard-shortcuts');
    const nav = page.getByRole('navigation', { name: 'Product navigation' });
    const current = nav.getByRole('link', { name: 'My settings', exact: true });
    await expect(current).toHaveAttribute('aria-current', /^(page|true)$/);
    await expect
      .poll(async () => {
        const box = await nav.boundingBox();
        const item = await current.boundingBox();
        return item!.x >= box!.x - 0.5 && item!.x + item!.width <= box!.x + box!.width + 0.5;
      })
      .toBe(true);
    expect(await page.evaluate(() => window.scrollY)).toBe(0);
  });
});
