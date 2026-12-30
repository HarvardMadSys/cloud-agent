import { type Locator, type Page } from '@playwright/test';
import { chatOnly, connectionList, connectionView, messagesOnly } from './modelConnectionFixtures';
import { barSlide, settled } from './motion';
import { expect, test } from './network-change';

// Where the settings pages put things, which only a laid-out page can show:
// the menu in a short window, labels and icons that end where their column
// does, and rows that wrap on a phone.

test.beforeEach(async ({ page, request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await page.route('**/api/v1/agent/model-connections', (route) =>
    route.fulfill({
      json: connectionList([
        connectionView({
          id: 'mconn_fixture',
          name: 'Fixture',
          base_url: 'https://staging.modelgateway.example.org/v1/compatible',
          model_status: [chatOnly('fixture-chat'), messagesOnly('fixture-messages')],
        }),
      ]),
    }),
  );
});

test.afterEach(async ({ request }) => {
  expect((await (await request.get('/__fixture/state')).json()).unknown).toEqual([]);
});

async function box(locator: Locator) {
  const found = await locator.boundingBox();
  if (!found) throw new Error('Not laid out');
  return { ...found, right: found.x + found.width, bottom: found.y + found.height };
}

const menu = (page: Page) => page.getByRole('navigation', { name: 'Settings' });

/** The right edge of a button's text, without its padding. */
const labelEnd = (button: Locator) =>
  button.evaluate((element) => {
    const range = document.createRange();
    range.selectNodeContents(element);
    return range.getBoundingClientRect().right;
  });

test('a short window brings the current page’s row into view and fades the end with more', async ({
  page,
}) => {
  await page.route('**/api/v1/agent/teams', (route) => route.fulfill({ json: { teams: [] } }));
  await page.route('**/api/v1/agent/team-join-requests', (route) =>
    route.fulfill({ json: { requests: [] } }),
  );
  await page.setViewportSize({ width: 1280, height: 420 });
  await page.goto('/settings/teams');
  const teams = menu(page).getByRole('link', { name: 'Teams' });
  await expect(teams).toHaveAttribute('aria-current', 'page');
  const [list, row] = [await box(menu(page)), await box(teams)];
  expect(row.bottom).toBeLessThanOrEqual(list.bottom + 1);
  // At the end of the list only its top fades.
  const fades = menu(page).locator('xpath=following-sibling::*');
  await expect(fades).toHaveCount(1);
  expect((await box(fades)).y).toBe(list.y);

  await page.goto('/settings/my-settings');
  await expect(menu(page).getByRole('link', { name: 'General' })).toBeVisible();
  await expect(fades).toHaveCount(1);
  expect((await box(fades)).bottom).toBe((await box(menu(page))).bottom);

  // Lower rows make them all fit well below the height of a small laptop's window.
  for (const height of [600, 900]) {
    await page.setViewportSize({ width: 1280, height });
    await expect(fades).toHaveCount(0);
  }
});

test('the bar of the current page slides to the one clicked, to the foot and back', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto('/settings/my-settings');
  const sidebar = page.locator('#agents-sidebar');
  const link = (name: string) => sidebar.getByRole('link', { name, exact: true });
  await expect(link('General')).toHaveAttribute('aria-current', 'page');
  await settled(sidebar);
  for (const name of ['Keyboard shortcuts', 'Getting started']) {
    const { pressedAt, startsAt, endsAt } = await barSlide(link(name));
    expect(Math.abs(startsAt - pressedAt)).toBeLessThan(1);
    expect(endsAt - startsAt).toBeGreaterThan(20);
  }
  // Back from the foot, which is outside the menu that scrolls: it starts at that menu's edge,
  // so rows that fit get nothing to scroll.
  const { startsAt, endsAt, scrolls } = await barSlide(link('General'));
  expect(startsAt - endsAt).toBeGreaterThan(20);
  expect(scrolls).toBe(0);
  await expect(sidebar.locator('[data-active-row-bar]')).toHaveCount(1);
});

test('a bar scrolled out of view leaves from the edge of the menu', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 400 });
  await page.goto('/settings/my-settings');
  await expect(menu(page).getByRole('link', { name: 'General' })).toHaveAttribute(
    'aria-current',
    'page',
  );
  await settled(page.locator('#agents-sidebar'));
  await menu(page).evaluate((element) => element.scrollTo(0, element.scrollHeight));
  const list = await box(menu(page));
  const foot = page.locator('#agents-sidebar').getByRole('link', { name: 'Getting started' });
  const { pressedAt, startsAt } = await barSlide(foot);
  expect(pressedAt).toBeLessThan(list.y - 24);
  expect(startsAt).toBeGreaterThan(list.y - 24);
  expect(startsAt).toBeLessThan(list.y + 1);
});

test('a ghost button’s label ends where its column does', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto('/settings/keyboard-shortcuts');
  const reset = page.getByRole('button', { name: 'Reset to defaults' });
  const column = await box(page.getByRole('region', { name: 'Navigation', exact: true }));
  expect(Math.abs((await labelEnd(reset)) - column.right)).toBeLessThan(1);
  const disable = page.getByRole('button', { name: 'Disable shortcut for Search tasks' });
  const single = await box(page.getByRole('switch', { name: 'Single-key shortcuts' }));
  expect(Math.abs((await labelEnd(disable)) - single.right)).toBeLessThan(1);
});

for (const width of [1280, 390]) {
  test(`the Models page lines up at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/settings/models');
    const card = page.getByRole('article', { name: 'Fixture' });
    const rows = card.getByRole('listitem');
    await expect(rows).toHaveCount(2);
    for (const row of await rows.all()) {
      // 16px of padding, then the chevron, whether or not the row wrapped.
      const chevron = await box(row.getByRole('button').locator('svg'));
      expect(Math.abs((await box(row)).right - 16 - chevron.right)).toBeLessThan(1);
    }

    await page.getByRole('button', { name: 'Add connection', exact: true }).click();
    // The form slides open.
    await expect(page.locator('main form')).toBeVisible();
    await settled(page.locator('main'));
    const form = await box(page.locator('main form'));
    const label = await box(page.getByText('Connection name', { exact: true }));
    // As far from the top as from the side: the hidden legend adds no gap.
    expect(label.y - form.y).toBeCloseTo(label.x - form.x, 0);
  });
}

test('a phone gives the name fields the row’s whole width', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/settings/my-settings');
  const first = page.getByLabel('First name', { exact: true });
  await expect(first).toBeEnabled();
  const form = await box(page.locator('main form'));
  const field = await box(first);
  // A border and 16px of padding on each side.
  expect(field.width).toBeCloseTo(form.width - 34, 0);
});

test.describe('with a touch pointer', () => {
  test.use({ hasTouch: true, isMobile: true });

  test('a wider icon button still ends its icon at the column’s edge', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/settings/models');
    const card = page.getByRole('article', { name: 'Fixture' });
    const more = card.getByRole('button', { name: 'More actions for Fixture' });
    expect((await box(more)).width).toBe(44);
    const column = await box(card);
    expect(Math.abs((await box(more.locator('svg'))).right - column.right)).toBeLessThan(1);
    const row = card.getByRole('listitem').first();
    const chevron = await box(row.getByRole('button').locator('svg'));
    expect(Math.abs((await box(row)).right - 16 - chevron.right)).toBeLessThan(1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  });
});
