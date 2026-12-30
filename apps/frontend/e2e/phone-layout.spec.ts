import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import {
  box as boxOf,
  configure,
  holdDown,
  listButton,
  noUnknownCalls,
  openWorkspace,
} from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

async function measured(request: APIRequestContext) {
  const timing = { attempt_id: 1, attempt_no: 1, continuity_mode: null, context_status: null };
  const config = { jobs: { source: { attempt_telemetry: [{ ...timing, duration_ms: 12_000 }] } } };
  await configure(request, config);
}
async function box(page: Page, selector: string) {
  const found = await page.locator(selector).first().boundingBox();
  if (!found) throw new Error(`Not laid out: ${selector}`);
  return found;
}

/** How far from the word itself a finger still presses a button that is a word in a line. */
const reach = (word: Locator) =>
  word.evaluate((button) => {
    const box = button.getBoundingClientRect();
    const across = box.x + box.width / 2;
    const middle = box.y + box.height / 2;
    const hits = (x: number, y: number) => document.elementFromPoint(x, y) === button;
    let top = middle;
    while (hits(across, top - 1)) top -= 1;
    let bottom = middle;
    while (hits(across, bottom + 1)) bottom += 1;
    const notice = button.closest('[role="alert"], [role="status"]')!.getBoundingClientRect();
    return {
      height: bottom - top,
      left: hits(box.x - 2, middle),
      right: hits(box.right + 6, middle),
      inside: top >= notice.top - 1 && bottom <= notice.bottom + 1,
    };
  });

test.afterEach(noUnknownCalls);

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

    const shell = await box(page, 'header:not(.agent-conversation-header)');
    expect(shell.height).toBe(52);
    await expect(page.locator('header:not(.agent-conversation-header) nav')).toHaveCount(0);
    await expect(page.locator('footer')).toHaveCount(0);
    // One bar: the task has no header of its own under it.
    await expect(page.locator('.agent-conversation-header')).toHaveCount(0);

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
    expect(reading).toBeGreaterThanOrEqual((568 * 2) / 3);
  });

  test('a turn’s View execution is a touch-sized target', async ({ page }) => {
    await page.goto('/source');
    await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
    const view = page.getByRole('button', { name: 'View execution' }).first();
    await expect(view).toBeVisible();
    const bounds = await view.boundingBox();
    if (!bounds) throw new Error('Not laid out: View execution');
    expect(bounds.height).toBeGreaterThanOrEqual(44);
  });

  test('a row gives its title and its second line all of its width but the mark’s', async ({
    page,
  }) => {
    await page.goto('/source');
    await listButton(page).click();
    const sidebar = page.locator('#agents-sidebar');
    const row = sidebar.getByRole('link', { name: /^Other conversation/ });
    await expect(row).toBeVisible();
    // For a screen reader and the keyboard; a finger holds the row.
    const more = row.locator('..').getByRole('button');
    await expect(more).toHaveAccessibleName('More actions for Other conversation');
    await expect(more).toHaveCSS('opacity', '0');
    const at = await boxOf(row);
    const mark = await boxOf(row.getByRole('img'));
    expect(at.x + at.width - (mark.x + mark.width)).toBe(12);
    const words = row.getByText('Other conversation', { exact: true });
    expect(mark.x - (await boxOf(words)).x - (await boxOf(words)).width).toBe(8);
  });

  test('a long press on a conversation row opens its menu, not the conversation', async ({
    page,
  }) => {
    await page.goto('/source');
    await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
    await listButton(page).click();
    const sidebar = page.locator('#agents-sidebar');
    const row = sidebar.getByRole('link', { name: /^Other conversation/ });
    await expect(row).toBeVisible();
    await settled(page.locator('body'));
    await holdDown(page, row);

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

  test('a retry at the end of a line is a full target that covers no row beside it', async ({
    page,
  }) => {
    const failed = { status: 503, json: { detail: 'Could not be read.' } };
    await page.route('**/api/v1/agent/projects', (route) => route.fulfill(failed));
    await page.route('**/api/v1/agent/jobs/source/files**', (route) => {
      if (new URL(route.request().url()).searchParams.get('path')) return route.fulfill(failed);
      const entries = [
        { name: 'src', path: 'src', kind: 'directory', size: 0 },
        { name: 'NOTES.md', path: 'NOTES.md', kind: 'file', size: 20 },
      ];
      return route.fulfill({ json: { source: 'workspace', path: '', kind: 'directory', entries } });
    });
    const target = { left: false, right: true, inside: true };
    await page.goto('/source');
    await listButton(page).click();
    const sidebar = page.locator('#agents-sidebar');
    const projects = sidebar.getByRole('button', { name: 'Retry', exact: true });
    await expect(projects).toBeVisible();
    await expect.poll(() => reach(projects)).toMatchObject(target);
    expect((await reach(projects)).height).toBeGreaterThanOrEqual(43);
    await page.keyboard.press('Escape');
    await expect(sidebar).not.toBeInViewport();

    await openWorkspace(page, 'Files');
    const workspace = page.getByRole('region', { name: 'Task workspace' });
    await workspace.getByRole('button', { name: 'src', exact: true }).click();
    const folder = workspace.getByRole('button', { name: 'Retry loading folder src' });
    await expect(folder).toBeVisible();
    await expect.poll(() => reach(folder)).toMatchObject(target);
    expect((await reach(folder)).height).toBeGreaterThanOrEqual(43);
  });

  test('a conversation row keeps permanent delete in its More menu', async ({ page }) => {
    await page.goto('/source');
    await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
    await listButton(page).click();
    const sidebar = page.locator('#agents-sidebar');
    const row = sidebar.getByRole('link', { name: /^Other conversation/ });
    await expect(row).toBeVisible();
    await expect(sidebar.getByRole('button', { name: /delete/i })).toHaveCount(0);
    await settled(page.locator('body'));
    await holdDown(page, row);
    const remove = page.getByRole('menuitem', { name: 'Permanently delete…', exact: true });
    await expect(remove).toBeVisible();
    const menu = await page.getByRole('menu').boundingBox();
    if (!menu) throw new Error('Not laid out: the row menu');
    expect(menu.x).toBeGreaterThanOrEqual(0);
    expect(menu.x + menu.width).toBeLessThanOrEqual(320);
    await remove.tap();
    const dialog = page.getByRole('dialog', { name: 'Permanently delete this task?' });
    await expect(dialog).toBeVisible();
    await dialog.getByRole('button', { name: 'Cancel', exact: true }).tap();
    await expect(dialog).toBeHidden();
    await expect(row.locator('..').getByRole('button')).toBeFocused();
  });
});

test('a narrow window shows a row’s More to the mouse and the keyboard, with every action in it', async ({
  page,
}) => {
  await page.setViewportSize({ width: 404, height: 685 });
  await page.goto('/source');
  await listButton(page).click();
  const sidebar = page.locator('#agents-sidebar');
  const row = sidebar.getByRole('link', { name: /^Other conversation/ });
  await expect(row).toBeVisible();
  await settled(page.locator('body'));
  const more = row.locator('..').getByRole('button');
  await expect(more).toHaveCount(1);
  await expect(more).toHaveCSS('opacity', '0');
  await row.hover();
  await expect(more).toHaveCSS('opacity', '1');
  await page.mouse.move(0, 0);
  await expect(more).toHaveCSS('opacity', '0');
  await row.focus();
  await page.keyboard.press('Tab');
  await expect(more).toBeFocused();
  await expect(more).toHaveCSS('opacity', '1');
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
  const activity = page.getByRole('button', { name: 'Activity: Standard', exact: true });
  await expect(activity).toBeVisible();
  await expect(activity).toHaveAttribute('title', 'Activity: Standard');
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
  await expect(about.getByTitle('a'.repeat(40), { exact: true })).toHaveText('aaaaaaa');
  // The fixture does not say when it was deployed.
  await expect(about.getByText('Not available')).toHaveCount(1);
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

  await row.hover();
  await expect(date).toBeHidden();
  for (const button of [pin, archive, more]) await expect(button).toHaveCSS('opacity', '1');
  expect(await left(pin)).toBeLessThan(await left(archive));
  expect(await left(archive)).toBeLessThan(await left(more));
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
