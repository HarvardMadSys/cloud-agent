import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Only a real browser lays the page out, so how much of a phone's screen the
// conversation keeps is measured here rather than read off class names. The
// shell's header, the job header, the footer and the sticky composer once left
// a 320 x 568 phone a strip of transcript a few pixels tall.
async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}
/**
 * The fixture's conversation ran for 12 seconds, so the line under the
 * composer has the task's time to show. It names no tool call, and a count of
 * none is left out.
 */
async function measured(request: APIRequestContext) {
  const timing = { attempt_id: 1, attempt_no: 1, continuity_mode: null, context_status: null };
  const config = { jobs: { source: { attempt_telemetry: [{ ...timing, duration_ms: 12_000 }] } } };
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
}
async function box(page: Page, selector: string) {
  const found = await page.locator(selector).first().boundingBox();
  if (!found) throw new Error(`Not laid out: ${selector}`);
  return found;
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

test.describe('on a phone', () => {
  test.use({
    viewport: { width: 320, height: 568 },
    isMobile: true,
    hasTouch: true,
  });

  test('the conversation keeps a usable share of the screen', async ({ page, request }) => {
    await measured(request);
    await page.goto('/source');
    const follow = page.getByLabel('Add a follow-up', { exact: true });
    await expect(follow).toBeVisible();

    // The shell's header is one slim row: the areas are in the account menu,
    // not in a row of their own.
    const shell = await box(page, 'header:not(.agent-conversation-header)');
    expect(shell.height).toBe(52);
    await expect(page.locator('header:not(.agent-conversation-header) nav')).toHaveCount(0);
    // No credits and build line under the page: About in the account menu has them.
    await expect(page.locator('footer')).toHaveCount(0);
    // The run controls fit one row: the view tabs sit beside the workspace toggle.
    const tabs = await box(page, 'nav[aria-label="Run views"]');
    const workspace = await box(page, 'button[aria-controls="job-workspace-pane"]');
    expect(Math.abs(tabs.y + tabs.height / 2 - (workspace.y + workspace.height / 2))).toBeLessThan(
      2,
    );

    // The conversation totals on the composer's status line are not drawn on a
    // phone, where they would add a line to the sticky block. They are rendered
    // before the height below is read, so the reading would include them if
    // they were drawn.
    const totals = page.getByLabel('Task totals', { exact: true });
    await expect(totals).toBeAttached();
    await expect(totals).toBeHidden();

    const reading = await page.evaluate(() => {
      const region = document.querySelector('[role="region"][aria-label="Task progress"]');
      const composer = document
        .querySelector('textarea[aria-label="Add a follow-up"]')
        ?.closest('.sticky');
      if (!region || !composer) return 0;
      return composer.getBoundingClientRect().top - region.getBoundingClientRect().top;
    });
    // About 180 px today; the strip this guards against was under 10.
    expect(reading).toBeGreaterThanOrEqual(568 / 4);
  });

  test('a turn’s View execution is a touch-sized target', async ({ page }) => {
    await page.goto('/source');
    await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
    const view = page.getByRole('button', { name: 'View execution' }).first();
    await expect(view).toBeVisible();
    // It was 21 px tall, under the 24 px minimum and far from the 44 px the
    // app gives its other touch controls.
    const bounds = await view.boundingBox();
    if (!bounds) throw new Error('Not laid out: View execution');
    expect(bounds.height).toBeGreaterThanOrEqual(44);
  });

  test('a conversation row gives its title the width beside More alone', async ({ page }) => {
    await page.goto('/source');
    await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Expand task list', exact: true }).click();
    const sidebar = page.locator('#agents-sidebar');
    const row = sidebar.getByRole('link', { name: 'Other conversation', exact: true });
    await expect(row).toBeVisible();
    // Pin and Archive are in More's menu. They took 96 px of every row beside
    // More, and cut a title to about 30 characters.
    await expect(row.locator('..').getByRole('button')).toHaveCount(1);
    const more = sidebar.getByRole('button', {
      name: 'More actions for Other conversation',
      exact: true,
    });
    await expect(more).toBeVisible();
    const padding = () => row.evaluate((element) => getComputedStyle(element).paddingRight);
    // More always shows on a touch screen, so a hovered or focused title must
    // not run underneath it.
    expect(await padding()).toBe('48px');
    await row.hover();
    expect(await padding()).toBe('48px');
    await row.focus();
    expect(await padding()).toBe('48px');
    const rowBox = await row.boundingBox();
    const moreBox = await more.boundingBox();
    if (!rowBox || !moreBox) throw new Error('Not laid out: the row or its More');
    expect(rowBox.x + rowBox.width - 48).toBeLessThanOrEqual(moreBox.x);
  });

  test('a long press on a conversation row opens its menu, not the conversation', async ({
    page,
  }) => {
    await page.goto('/source');
    await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Expand task list', exact: true }).click();
    const sidebar = page.locator('#agents-sidebar');
    const row = sidebar.getByRole('link', { name: 'Other conversation', exact: true });
    await expect(row).toBeVisible();
    const bounds = await row.boundingBox();
    if (!bounds) throw new Error('Not laid out: the row');
    const point = { x: bounds.x + bounds.width / 3, y: bounds.y + bounds.height / 2 };
    // Playwright's touchscreen only taps, so the press goes to Chromium directly.
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [point] });
    await page.waitForTimeout(800);
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });

    const menu = page.getByRole('menu', { name: 'More actions for Other conversation' });
    await expect(menu).toBeVisible();
    await expect(menu.getByRole('menuitem')).toHaveText([
      'Pin task',
      'Archive task',
      'Permanently delete…',
    ]);
    await expect(menu.getByRole('menuitem', { name: 'Pin task' })).toBeFocused();
    const placed = await menu.boundingBox();
    if (!placed) throw new Error('Not laid out: the row menu');
    expect(placed.x).toBeGreaterThanOrEqual(0);
    expect(placed.x + placed.width).toBeLessThanOrEqual(320);
    await page.waitForTimeout(300);
    expect(new URL(page.url()).pathname).toBe('/source');

    await page.keyboard.press('Escape');
    await expect(menu).toBeHidden();
    await row.tap();
    await page.waitForURL('**/other');
  });

  test('a conversation row keeps permanent delete in its More menu', async ({ page }) => {
    await page.goto('/source');
    await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Expand task list', exact: true }).click();
    const sidebar = page.locator('#agents-sidebar');
    await expect(
      sidebar.getByRole('link', { name: 'Other conversation', exact: true }),
    ).toBeVisible();
    // Every row's actions show on a touch screen: none of them deletes.
    await expect(sidebar.getByRole('button', { name: /delete/i })).toHaveCount(0);
    const more = sidebar.getByRole('button', {
      name: 'More actions for Other conversation',
      exact: true,
    });
    await expect(more).toBeVisible();
    const target = await more.boundingBox();
    if (!target) throw new Error('Not laid out: More');
    expect(target.height).toBeGreaterThanOrEqual(44);

    await more.tap();
    const remove = page.getByRole('menuitem', { name: 'Permanently delete…', exact: true });
    await expect(remove).toBeVisible();
    // The menu opens beside a row at the sidebar's edge; it stays on screen.
    const menu = await page.getByRole('menu').boundingBox();
    if (!menu) throw new Error('Not laid out: the row menu');
    expect(menu.x).toBeGreaterThanOrEqual(0);
    expect(menu.x + menu.width).toBeLessThanOrEqual(320);
    await remove.tap();
    const dialog = page.getByRole('dialog', { name: 'Permanently delete this task?' });
    await expect(dialog).toBeVisible();
    await dialog.getByRole('button', { name: 'Cancel', exact: true }).tap();
    await expect(dialog).toBeHidden();
    await expect(more).toBeFocused();
  });
});

test('a narrow window keeps More alone on a row, with Pin and Archive in its menu', async ({
  page,
}) => {
  await page.setViewportSize({ width: 404, height: 685 });
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Expand task list', exact: true }).click();
  const sidebar = page.locator('#agents-sidebar');
  const row = sidebar.getByRole('link', { name: 'Other conversation', exact: true });
  await expect(row).toBeVisible();
  await expect(row.locator('..').getByRole('button')).toHaveCount(1);
  expect(await row.evaluate((element) => getComputedStyle(element).paddingRight)).toBe('48px');
  const more = sidebar.getByRole('button', {
    name: 'More actions for Other conversation',
    exact: true,
  });
  await expect(more).toBeVisible();
  await more.focus();
  await page.keyboard.press('ArrowDown');
  const menu = page.getByRole('menu', { name: 'More actions for Other conversation' });
  await expect(menu.getByRole('menuitem')).toHaveText([
    'Pin task',
    'Archive task',
    'Permanently delete…',
  ]);
  await expect(menu.getByRole('menuitem', { name: 'Pin task' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(menu).toBeHidden();
  await expect(more).toBeFocused();
});

test('a desktop window keeps the activity label and shows the build under About, not in a footer', async ({
  page,
}) => {
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  // The control is its icon at every width; the level it holds (Compact, for an
  // account that has chosen none) is its name and its tooltip, not text beside it.
  const activity = page.getByRole('button', { name: 'Activity: Compact', exact: true });
  await expect(activity).toBeVisible();
  await expect(activity).toHaveAttribute('title', 'Activity: Compact');
  expect((await activity.boundingBox())!.width).toBeLessThan(64);
  await expect(page.locator('footer')).toHaveCount(0);

  const account = page.getByRole('button', { name: /^Account menu/ }).first();
  await account.click();
  await page
    .getByRole('menu', { name: 'Account menu', exact: true })
    .getByRole('menuitem', { name: 'About', exact: true })
    .click();
  const about = page.getByRole('dialog', { name: 'About Browser Regression Fixture' });
  await expect(about).toBeVisible();
  // The fixture deploys no release, so both facts say they are not known.
  await expect(about.getByText('Not available')).toHaveCount(2);
  await expect(about.getByRole('link', { name: 'Terms', exact: true })).toHaveAttribute(
    'href',
    '/terms',
  );
  await page.keyboard.press('Escape');
  await expect(about).toHaveCount(0);
  await expect(account).toBeFocused();
});

test('a desktop window keeps the conversation totals on the composer', async ({
  page,
  request,
}) => {
  await measured(request);
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  await expect(page.getByLabel('Task totals', { exact: true })).toHaveText('Elapsed 12s');
});

test('a desktop row keeps its title’s width on hover and focus, with Pin, Archive and More over the time', async ({
  page,
}) => {
  const longTitle = 'A long conversation title that fills the available sidebar width';
  await page.clock.setFixedTime(new Date('2026-11-09T12:00:00Z'));
  await page.route('**/api/v1/agent/conversations?*', async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    for (const row of body.conversations) {
      if (row.job.id === 'other') {
        row.job.title = row.title = longTitle;
        row.last_activity_at = '2025-12-31T12:00:00Z';
      }
    }
    await route.fulfill({ response, json: body });
  });
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  const row = page.locator('#agents-sidebar').getByRole('link', { name: longTitle, exact: true });
  const title = row.getByText(longTitle, { exact: true });
  const date = row.getByText('12/31/2025', { exact: true });
  const more = row
    .locator('..')
    .getByRole('button', { name: `More actions for ${longTitle}`, exact: true });
  // Pin and Archive are buttons of the row for a mouse, before More.
  const pin = row.locator('..').getByRole('button', { name: 'Pin task', exact: true });
  const archive = row.locator('..').getByRole('button', { name: 'Archive task', exact: true });
  await expect(row.locator('..').getByRole('button')).toHaveCount(3);
  await expect(row).toBeVisible();
  await page.mouse.move(0, 0);
  const left = (locator: Locator) =>
    locator.evaluate((element) => element.getBoundingClientRect().left);
  const titleRight = () => title.evaluate((element) => element.getBoundingClientRect().right);
  const fade = () =>
    row.evaluate((element) => getComputedStyle(element.firstElementChild!).maskImage);
  const restRight = await titleRight();
  await expect(date).toBeVisible();
  for (const button of [pin, archive, more]) await expect(button).toHaveCSS('opacity', '0');
  expect(restRight).toBeLessThan(await left(date));
  expect(await fade()).toBe('none');

  // On hover the buttons take the time's place, and the title does not move.
  await row.hover();
  await expect(date).toBeHidden();
  for (const button of [pin, archive, more]) await expect(button).toHaveCSS('opacity', '1');
  expect(await left(pin)).toBeLessThan(await left(archive));
  expect(await left(archive)).toBeLessThan(await left(more));
  // Neither is a tab stop: the keyboard reaches both through More.
  for (const button of [pin, archive]) await expect(button).toHaveAttribute('tabindex', '-1');
  expect(await titleRight()).toBe(restRight);
  expect(await left(more)).toBeGreaterThan(restRight);
  expect(await fade()).toMatch(/^linear-gradient/);
  const box = (await more.boundingBox())!;
  expect([box.width, box.height]).toEqual([32, 32]);

  await page.mouse.move(0, 0);
  await expect(date).toBeVisible();
  await row.focus();
  await expect(date).toBeHidden();
  await expect(more).toHaveCSS('opacity', '1');
  expect(await titleRight()).toBe(restRight);
});

test('a desktop row’s More menu opens over the page and is used from the keyboard', async ({
  page,
}) => {
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  const sidebar = page.locator('#agents-sidebar');
  const row = sidebar.getByRole('link', { name: 'Other conversation', exact: true });
  await row.hover();
  await expect(sidebar.getByRole('button', { name: /delete/i })).toHaveCount(0);
  const more = sidebar.getByRole('button', {
    name: 'More actions for Other conversation',
    exact: true,
  });
  // A click checks that nothing on the page covers the menu where it opens.
  await more.click();
  const menu = page.getByRole('menu', { name: 'More actions for Other conversation' });
  await expect(menu.getByRole('menuitem')).toHaveText([
    'Pin task',
    'Archive task',
    'Permanently delete…',
  ]);
  await expect(menu.getByRole('menuitem', { name: 'Pin task' })).toBeFocused();
  const remove = page.getByRole('menuitem', { name: 'Permanently delete…', exact: true });
  await page.keyboard.press('Escape');
  await expect(remove).toBeHidden();
  await expect(more).toBeFocused();

  await page.keyboard.press('ArrowUp');
  await expect(remove).toBeFocused();
  await remove.click();
  const dialog = page.getByRole('dialog', { name: 'Permanently delete this task?' });
  await expect(dialog.getByRole('button', { name: 'Cancel', exact: true })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(more).toBeFocused();
});
