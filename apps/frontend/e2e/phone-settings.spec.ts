import type { Locator, Page } from '@playwright/test';
import { configure, noUnknownCalls } from './fixture';
import { providedSource } from '../src/test/connectionConfig';
import { settled } from './motion';
import { expect, test } from './network-change';
import { routeSettings, SETTINGS_TABS } from './settingsFixtures';
import { routeOwnerUsage } from './usageFixtures';

// Settings and Usage on a phone: one bar with the page's name, and cards on a grey ground.

const bar = (page: Page) => page.locator('header.app-bar');
const box = async (locator: Locator) => (await locator.boundingBox())!;
const style = (locator: Locator, name: string) =>
  locator.evaluate((element, of) => getComputedStyle(element).getPropertyValue(of), name);

/** How high a finger finds the button, over its middle. */
const reach = (button: Locator) =>
  button.evaluate((element) => {
    const { x, y, width, height } = element.getBoundingClientRect();
    const hit = (at: number) => document.elementFromPoint(x + width / 2, at) === element;
    let top = y + height / 2;
    let bottom = top;
    while (hit(top - 1)) top -= 1;
    while (hit(bottom + 1)) bottom += 1;
    return { height, reach: bottom - top + 1 };
  });

test.use({ viewport: { width: 390, height: 664 }, isMobile: true, hasTouch: true });
test.beforeEach(async ({ page }) => {
  await routeSettings(page);
});
test.afterEach(noUnknownCalls);

test('the bar has the way back, the page’s name and what it adds', async ({ page }) => {
  await page.goto('/settings/models');
  const title = bar(page).getByRole('heading', { level: 1, name: 'Models' });
  await expect(title).toBeVisible();
  // The one heading of the page, in the middle of the screen, and no app name beside it.
  await expect(page.getByRole('heading', { level: 1 })).toHaveCount(1);
  const { x, width } = await box(title);
  expect(Math.abs(x + width / 2 - 195)).toBeLessThanOrEqual(1);
  await expect(bar(page).getByRole('link')).toBeHidden();

  const add = bar(page).getByRole('button', { name: 'Add connection' });
  expect(await box(add)).toMatchObject({ width: 44, height: 44 });
  await add.tap();
  await expect(add).toBeHidden();
  await expect(page.getByRole('button', { name: 'Cancel' })).toBeVisible();
});

test('the plus is there while the reader’s own connections are folded', async ({ page }) => {
  await page.route('**/api/v1/agent/config', async (route) => {
    const config = await (await route.fetch()).json();
    return route.fulfill({ json: { ...config, provided_sources: [providedSource(['house'])] } });
  });
  await page.goto('/settings/models');
  const folded = page.getByRole('button', { name: 'Personal model connections', exact: true });
  await expect(folded).toHaveAttribute('aria-expanded', 'false');
  const add = bar(page).getByRole('button', { name: 'Add connection' });
  expect(await box(add)).toMatchObject({ width: 44, height: 44 });
  await add.tap();
  await expect(folded).toHaveAttribute('aria-expanded', 'true');
});

test('back uncovers the sections, and a section comes over them', async ({ page }) => {
  await page.goto('/settings/account');
  await bar(page).getByRole('button', { name: 'Expand settings navigation' }).tap();
  const sections = page.getByRole('navigation', { name: 'Settings' });
  await expect(sections.getByRole('link', { name: 'Account' })).toHaveAttribute(
    'aria-current',
    'page',
  );
  await sections.getByRole('link', { name: 'Memory' }).tap();
  await expect(bar(page).getByRole('heading', { name: 'Memory' })).toBeInViewport();
  await expect(sections).not.toBeInViewport();
});

test('cards are white on grey, and in the dark have a line', async ({ page }) => {
  await page.goto('/settings/account');
  const card = page.locator('.ui-rows').first();
  await expect(card).toBeVisible();
  const ground = 'rgb(240, 240, 243)';
  for (const part of [bar(page), page.locator('#agents-workspace')])
    expect(await style(part, 'background-color')).toBe(ground);
  expect(await style(card, 'background-color')).toBe('rgb(255, 255, 255)');
  expect(await style(card, 'border-radius')).toBe('14px');
  expect(await style(card, 'border-top-color')).toBe('rgba(0, 0, 0, 0)');

  await page.evaluate(() => document.documentElement.classList.add('dark'));
  expect(await style(page.locator('#agents-workspace'), 'background-color')).toBe(
    await style(card, 'background-color'),
  );
  expect(await style(card, 'border-top-color')).not.toBe('rgba(0, 0, 0, 0)');
});

test('a button in a card is low, and a finger finds all of 44px', async ({ page }) => {
  await page.goto('/settings/account');
  const change = page.getByRole('button', { name: /^Change/ }).first();
  await expect(change).toBeVisible();
  const found = await reach(change);
  expect(found.height).toBe(34);
  expect(found.reach).toBeGreaterThanOrEqual(44);
});

test('an odd last figure takes a whole row', async ({ page }) => {
  await routeOwnerUsage(page);
  await page.goto('/usage');
  const figures = page.locator('.ui-stat-cells').first().locator('> *');
  await expect(figures).toHaveCount(3);
  const [first, , last] = await Promise.all([0, 1, 2].map((at) => box(figures.nth(at))));
  expect(last.width).toBeGreaterThan(first.width * 1.9);
  await expect(bar(page).getByRole('heading', { name: 'Usage' })).toBeVisible();
});

for (const { path } of SETTINGS_TABS) {
  test(`${path} fits a narrow phone`, async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 568 });
    await page.goto(path);
    await expect(bar(page).getByRole('heading', { level: 1 })).toBeVisible();
    await expect(page.locator('.ui-rows').first()).toBeVisible();
    const main = page.locator('#agents-workspace');
    expect(await main.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
  });
}

/** Holds each read until it is let go. */
function gates(paths: string[]) {
  const open = new Map<string, () => void>();
  const waits = new Map(
    paths.map((path) => [path, new Promise<void>((resolve) => open.set(path, resolve))]),
  );
  return {
    ready: (path: string) => waits.get(path) ?? Promise.resolve(),
    answer: (path: string) => open.get(path)!(),
  };
}

test('the companion’s row has its height before its name is there', async ({ page }) => {
  for (const companion of ['eevee', 'jigglypuff', 'charmander']) {
    const profile = gates(['/agent/profile']);
    await page.unrouteAll();
    await routeSettings(page, profile.ready);
    await page.route('**/api/v1/agent/profile', async (route) => {
      await profile.ready('/agent/profile');
      await route.fulfill({
        json: {
          email: 'browser@example.invalid',
          first_name: 'Browser',
          last_name: 'Owner',
          image_data_url: null,
          companion,
          companion_chosen: false,
          companion_data_url: null,
          revision: 1,
        },
      });
    });
    await page.goto('/settings/my-settings');
    const first = page.getByRole('textbox', { name: 'First name' });
    await expect(page.getByRole('button', { name: 'Choose your Pokémon' })).toBeVisible();
    const { y } = await box(first);
    profile.answer('/agent/profile');
    await expect(page.getByRole('button', { name: new RegExp(companion, 'i') })).toBeVisible();
    expect((await box(first)).y).toBe(y);
  }
});

for (const order of [
  ['/agent/mcp/connections', '/agent/skills'],
  ['/agent/skills', '/agent/mcp/connections'],
])
  test(`Skills are not pushed down by the servers over them, read ${order.join(' before ')}`, async ({
    page,
  }) => {
    const lists = gates(order);
    await page.unrouteAll();
    await routeSettings(page, lists.ready);
    await page.goto('/settings/plugins');
    const skills = page.getByRole('heading', { name: 'Skills' });
    const seen: number[] = [];
    const note = async () => {
      await settled(page.locator('body'));
      if (await skills.isVisible()) seen.push((await box(skills)).y);
    };
    await expect(page.getByText('Loading servers…')).toBeVisible();
    await note();
    for (const path of order) {
      const answered = page.waitForResponse((response) => response.url().endsWith(path));
      lists.answer(path);
      await answered;
      await note();
    }
    await expect(page.getByText('Fixture tools')).toBeVisible();
    await expect(skills).toBeVisible();
    await note();
    expect(new Set(seen).size).toBe(1);
  });

test('Archived has its name in the bar too', async ({ page, request }) => {
  await configure(request, {});
  await page.route('**/api/v1/agent/sessions?*', (route) =>
    route.fulfill({ json: { sessions: [], total: 0, next_cursor: null } }),
  );
  await page.goto('/archived');
  await expect(bar(page).getByRole('heading', { name: 'Archived tasks' })).toBeVisible();
  await expect(page.getByRole('heading', { level: 1 })).toHaveCount(1);
});
