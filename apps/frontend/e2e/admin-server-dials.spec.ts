import type { Locator, Page } from '@playwright/test';
import { answerTo } from './adminPages';
import { routeAdmin } from './adminTabFixtures';
import { expect, test } from './network-change';

const NAME = 'cloudlab-node-0';
const LAST = 'cloudlab-node-7';

const dials = (page: Page) => page.getByRole('list', { name: 'Server inventory' });
const table = (page: Page) => page.getByRole('table', { name: 'Server inventory' });
const view = (page: Page, name: string) => page.getByRole('button', { name, exact: true });

/** The first server as a group: one machine that takes no new sandboxes and one not up yet. */
async function routeGroup(page: Page) {
  const servers = answerTo('servers', 'many') as Record<
    'allocations' | 'hosts',
    Record<string, unknown>[]
  >;
  const [group, ...others] = servers.allocations;
  const nodes = ['compute-000', 'compute-001', ''].map((host, index) => ({
    address: null,
    port: null,
    username: null,
    id: `node-${index}`,
    name: `machine-${index}`,
    hosts: index < 2 ? [host] : [],
  }));
  const hosts = servers.hosts.map((host) =>
    host.host === 'compute-000' ? { ...host, status: 'online', allows_new_groups: false } : host,
  );
  await page.route('**/api/admin/agent/servers', (route) =>
    route.fulfill({ json: { ...servers, hosts, allocations: [{ ...group, nodes }, ...others] } }),
  );
}

test('the choice between dials and a table is kept', async ({ page }) => {
  await routeAdmin(page);
  await page.goto('/admin/servers');
  await expect(dials(page).getByRole('listitem')).toHaveCount(8);
  await view(page, 'Table').click();
  await expect(table(page).getByRole('row')).toHaveCount(9);
  await page.reload();
  await expect(table(page)).toBeVisible();
  await view(page, 'Dials').click();
  await expect(dials(page)).toBeVisible();
});

for (const [pointer, touch] of [
  ['a mouse', false],
  ['a finger', true],
] as const)
  test.describe(`with ${pointer}`, () => {
    test.use({ viewport: { width: 1024, height: 800 }, hasTouch: touch, isMobile: touch });

    test('the rows of the table are as high as those drawn in their place', async ({ page }) => {
      await routeAdmin(page);
      await page.goto('/admin/servers');
      await view(page, 'Table').click();
      const height = (row: Locator) => row.evaluate((it) => it.getBoundingClientRect().height);
      const row = await height(table(page).getByRole('row').nth(1));
      let answer = () => {};
      const held = new Promise<void>((resolve) => (answer = resolve));
      await page.route('**/api/admin/agent/servers', async (route) => {
        await held;
        await route.fallback();
      });
      await page.reload();
      expect(await height(page.locator('[data-outline] tbody tr').first())).toBe(row);
      answer();
      await expect(table(page)).toBeVisible();
    });
  });

test('a card shows the ring under the pointer, and opens its server anywhere', async ({ page }) => {
  await routeAdmin(page);
  await page.goto('/admin/servers');
  const card = dials(page).getByRole('listitem', { name: NAME });
  const dial = card.locator('div > svg');
  const box = (await dial.boundingBox())!;
  const middle = card.locator('div:has(> svg) > span');
  await expect(middle).toHaveText('2of 3');
  // On the top of a ring, by its radius in the drawing's 160 units.
  const pointAt = (radius: number) =>
    page.mouse.move(box.x + box.width / 2, box.y + (box.height * (80 - radius)) / 160);
  await pointAt(58);
  await expect(middle).toHaveText('37%CPU');
  await pointAt(45);
  await expect(middle).toHaveText('33%Memory');
  await page.mouse.down();
  await page.mouse.up();
  await expect(page.getByRole('heading', { level: 1, name: NAME })).toBeVisible();
});

test('the menu of a card opens over its link, and asks over the list', async ({ page }) => {
  await routeAdmin(page);
  await routeGroup(page);
  await page.goto('/admin/servers');
  const menu = dials(page).getByRole('button', { name: `Actions for ${NAME}` });
  await menu.click();
  const items = page.getByRole('menuitem');
  // Its corners are over the next cards, which must not cover it.
  for (const item of await items.all()) await item.click({ trial: true });
  await items.filter({ hasText: 'Remove server' }).click();
  await expect(page.getByRole('dialog', { name: `Remove ${NAME}?` })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(menu).toBeFocused();
  await expect(page).toHaveURL(/\/admin\/servers$/);
});

test('a group shows the machine under the pointer, and its row opens that machine', async ({
  page,
}) => {
  await routeAdmin(page);
  await routeGroup(page);
  await page.goto('/admin/servers');
  const card = dials(page).getByRole('listitem', { name: NAME });
  const row = card.getByRole('listitem', { name: 'machine-1' });
  await expect(card.getByText('Top CPU')).toBeVisible();
  const box = (await row.boundingBox())!;
  await page.mouse.move(box.x + box.width - 80, box.y + box.height - 12);
  await expect(card.getByText('Top CPU')).toHaveCount(0);
  await page.mouse.down();
  await page.mouse.up();
  await expect(page).toHaveURL(/\/admin\/servers\/compute-001$/);
  // Its page names a machine as the machine reports itself.
  await expect(page.getByRole('combobox', { name: 'Node' }).first()).toHaveText('compute-001');
});

for (const [name, viewport] of [
  ['desktop', { width: 1280, height: 640 }],
  ['phone', { width: 390, height: 844 }],
] as const)
  test.describe(name, () => {
    test.use({ viewport, hasTouch: name === 'phone' });

    for (const shown of ['Dials', 'Table'])
      test(`back from a server is at its place among the ${shown.toLowerCase()}`, async ({
        page,
      }) => {
        await routeAdmin(page);
        await routeGroup(page);
        await page.goto('/admin/servers');
        await view(page, shown).click();
        const list = shown === 'Dials' ? dials(page) : table(page);
        for (const opened of [
          list.getByRole('link', { name: 'machine-1', exact: true }),
          list.getByRole('link', { name: LAST, exact: true }),
        ]) {
          await opened.scrollIntoViewIfNeeded();
          const top = async () => (await opened.boundingBox())!.y;
          const before = await top();
          const entry = () =>
            page.evaluate(
              () =>
                (window as unknown as { navigation: { currentEntry: { index: number } } })
                  .navigation.currentEntry.index,
            );
          const at = await entry();
          for (const back of [
            () => page.goBack(),
            async () => {
              // A server's tabs are pages of their own.
              await page.getByRole('link', { name: 'History', exact: true }).click();
              await expect(page).toHaveURL(/\/history$/);
              // The one over the heading. The sidebar's opens the list anew.
              const content = page.getByRole('main');
              await content.getByRole('link', { name: 'Servers', exact: true }).click();
            },
          ]) {
            await opened.click();
            await expect(page).toHaveURL(/\/admin\/servers\/./);
            await back();
            await expect(page).toHaveURL('/admin/servers');
            await expect(opened).toBeFocused();
            expect(Math.abs((await top()) - before)).toBeLessThan(2);
            expect(await entry()).toBe(at);
          }
        }
      });
  });

test('the cards fit a phone', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 760 });
  await routeAdmin(page);
  await routeGroup(page);
  await page.goto('/admin/servers');
  const card = dials(page).getByRole('listitem', { name: NAME });
  await expect(card.getByText('Not accepting new sandboxes')).toBeVisible();
  await expect(card.getByText('Awaiting agent')).toBeVisible();
  const cut = await dials(page).evaluate(
    (list) =>
      [...list.querySelectorAll('li, dl, dl > div, dd, dt, a')].filter(
        (element) =>
          element.scrollWidth > element.clientWidth + 1 &&
          getComputedStyle(element).display !== 'inline',
      ).length,
  );
  expect(cut).toBe(0);
  // Nothing of a machine's line is printed over another part of it.
  const overlaps = await card.getByRole('list').evaluate((list) => {
    list.querySelectorAll('.sr-only').forEach((unseen) => unseen.remove());
    return [...list.children].flatMap((line) => {
      const boxes = [...line.children].map((part) => {
        const range = document.createRange();
        range.selectNodeContents(part);
        return range.getBoundingClientRect();
      });
      return boxes.filter((one, index) =>
        boxes
          .slice(index + 1)
          .some(
            (other) =>
              Math.min(one.right, other.right) - Math.max(one.left, other.left) > 1 &&
              Math.min(one.bottom, other.bottom) - Math.max(one.top, other.top) > 1,
          ),
      );
    });
  });
  expect(overlaps).toEqual([]);
});
