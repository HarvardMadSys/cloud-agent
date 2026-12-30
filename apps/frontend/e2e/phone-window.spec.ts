import type { Locator, Page } from '@playwright/test';
import { EVENTS } from './contextFixture';
import { box, configure, messageBox, noUnknownCalls, openTaskSheet, state } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

// What a phone does to a window: a camera and a home bar over its edges, a keyboard over its lower
// half, and a finger where a laptop has a pointer.

const PHONE = { width: 393, height: 720 };
const CAMERA = 59;
const HOME_BAR = 34;

test.use({ viewport: PHONE, isMobile: true, hasTouch: true });
test.beforeEach(async ({ page, request }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await configure(request, { threadEvents: { source: EVENTS } });
});
test.afterEach(noUnknownCalls);

/** The window of a phone whose screen has a camera and a home bar. */
async function cover(page: Page) {
  const session = await page.context().newCDPSession(page);
  await session.send('Emulation.setSafeAreaInsetsOverride', {
    insets: { top: CAMERA, bottom: HOME_BAR },
  });
}

/** The controls and fields that a finger could not reach, or that are drawn under the camera. */
const covered = (page: Page) =>
  page
    .locator('button, a[href], input, textarea, [role=menuitem]')
    .filter({ visible: true })
    .evaluateAll(
      (all, { top, bottom }) =>
        all
          .filter((control) => {
            const at = control.getBoundingClientRect();
            const x = at.x + at.width / 2;
            // The strip beside the open list is as tall as the window: its middle is in reach.
            if (at.height >= bottom - top) return false;
            // Drawn, and not scrolled out of its list or behind a layer.
            const shown = [at.top + 2, at.bottom - 2].some((y) =>
              control.contains(document.elementFromPoint(x, y)),
            );
            return shown && (at.top < top || at.bottom > bottom);
          })
          .map((control) => control.getAttribute('aria-label') ?? control.textContent),
      { top: CAMERA, bottom: PHONE.height - HOME_BAR },
    );

/** The colour drawn at a point of the window, from the first ground under it. */
const ground = (page: Page, y: number) =>
  page.evaluate(
    ([x, at]) =>
      document
        .elementsFromPoint(x, at)
        .map((element) => getComputedStyle(element).backgroundColor)
        .find((color) => color !== 'rgba(0, 0, 0, 0)'),
    [PHONE.width / 2, y],
  );

test('nothing is under the camera or the home bar, and the page is drawn there', async ({
  page,
}) => {
  await cover(page);
  await page.goto('/');
  await expect(page.getByRole('textbox', { name: 'What shall we build?' })).toBeVisible();
  expect(await covered(page)).toEqual([]);
  expect(await ground(page, 1)).toBe('rgb(255, 255, 255)');
  expect(await ground(page, PHONE.height - 1)).toBe('rgb(255, 255, 255)');

  await page.getByRole('button', { name: 'Expand task list' }).tap();
  const account = page.locator('#agents-sidebar').getByRole('button', { name: /^Account menu/ });
  await expect(account).toBeInViewport();
  await settled(page.locator('body'));
  expect(await covered(page)).toEqual([]);
  expect(await ground(page, PHONE.height - 1)).toBe('rgb(248, 248, 250)');
  // The list's own menus, too.
  await account.tap();
  await expect(page.getByRole('menuitem', { name: 'Log out' })).toBeVisible();
  expect(await covered(page)).toEqual([]);

  await page.goto('/source');
  await expect(messageBox(page)).toBeVisible();
  expect(await covered(page)).toEqual([]);
  const sheet = await openTaskSheet(page);
  await settled(sheet);
  // Its rows scroll under the home bar, and the last one stops above it.
  await sheet.getByRole('button', { name: 'Permanently delete…' }).scrollIntoViewIfNeeded();
  await sheet.evaluate((node) =>
    [node, ...node.querySelectorAll('*')].forEach((part) => (part.scrollTop = part.scrollHeight)),
  );
  expect(await covered(page)).toEqual([]);
  await sheet.getByRole('button', { name: /^Changes/ }).tap();
  const workspace = page.locator('#job-workspace-pane');
  await expect(workspace).toBeVisible();
  await settled(page.locator('body'));
  const { x, y, height } = await box(workspace);
  expect([x, y + height]).toEqual([0, PHONE.height - HOME_BAR]);
  expect(await ground(page, PHONE.height - 1)).toBe('rgb(255, 255, 255)');
  expect(await covered(page)).toEqual([]);
});

/** A Safari that lays the keyboard over the window and moves the view to the field. */
async function keyboardOverWindow(page: Page) {
  await page.addInitScript(() => {
    const view = Object.assign(new EventTarget(), {
      width: innerWidth,
      height: innerHeight,
      offsetTop: 0,
      offsetLeft: 0,
      pageTop: 0,
      pageLeft: 0,
      scale: 1,
    });
    Object.defineProperty(window, 'visualViewport', { value: view });
  });
  return (height: number, offsetTop = 0) =>
    page.evaluate(
      (next) => {
        Object.assign(window.visualViewport!, next);
        window.visualViewport!.dispatchEvent(new Event('resize'));
      },
      { height, offsetTop },
    );
}

test('the message box stays over a keyboard that covers the window', async ({ page }) => {
  const show = await keyboardOverWindow(page);
  await page.goto('/source');
  const field = page.getByLabel('Add a follow-up', { exact: true });
  await field.tap();
  const atRest = await box(messageBox(page));

  await show(384, 120);
  const typing = await box(messageBox(page));
  expect(typing.y).toBeGreaterThan(120);
  expect(typing.y + typing.height).toBeLessThanOrEqual(120 + 384);
  expect((await box(page.getByRole('banner').first())).y).toBeCloseTo(120, 0);

  await show(PHONE.height);
  await expect.poll(() => box(messageBox(page))).toEqual(atRest);
});

test('a dialog is over the keyboard too', async ({ page }) => {
  const show = await keyboardOverWindow(page);
  await page.goto('/source');
  await (await openTaskSheet(page)).getByRole('button', { name: 'Rename' }).tap();
  const field = page.getByRole('textbox', { name: 'Task name' });
  await expect(field).toBeFocused();
  await show(384);
  const at = await box(field);
  expect(at.y + at.height).toBeLessThan(384);
});

const drawn = (control: Locator) =>
  control.evaluate((element) => {
    const { backgroundColor, backgroundImage } = getComputedStyle(element);
    return { backgroundColor, tinted: backgroundImage !== 'none' };
  });

test('a control answers a press, and shows nothing of it afterwards', async ({ page }) => {
  await page.goto('/source');
  const actions = page.getByRole('button', { name: 'Task actions' });
  const before = await drawn(actions);
  expect(before.tinted).toBe(false);

  // A browser under test marks nothing as pressed for a touch, so the mouse holds it down.
  const { x, y, width, height } = await box(actions);
  await page.mouse.move(x + width / 2, y + height / 2);
  await page.mouse.down();
  await expect.poll(async () => (await drawn(actions)).tinted).toBe(true);
  await page.mouse.move(0, PHONE.height / 2);
  await page.mouse.up();
  await expect.poll(() => drawn(actions)).toEqual(before);
});

test('a menu that a tap opened marks no row until a key is pressed', async ({ page }) => {
  await page.goto('/source');
  await page.getByRole('button', { name: 'Expand task list' }).tap();
  const actions = page.getByRole('button', { name: 'View options' });
  await expect(actions).toBeVisible();
  const before = await drawn(actions);
  await actions.tap();
  const rows = page.getByRole('menuitemradio');
  // The view in use, where the menu puts the focus.
  await expect(rows.nth(1)).toBeFocused();
  expect((await drawn(rows.nth(0))).backgroundColor).toBe('rgba(0, 0, 0, 0)');
  await page.keyboard.press('ArrowUp');
  await expect(rows.nth(0)).toBeFocused();
  await expect
    .poll(async () => (await drawn(rows.nth(0))).backgroundColor)
    .not.toBe('rgba(0, 0, 0, 0)');

  await page.keyboard.press('Escape');
  await expect(rows).toHaveCount(0);
  await expect.poll(() => drawn(actions)).toEqual(before);
});

test('Return breaks the line, and Send or Ctrl with it sends', async ({ page, request }) => {
  await page.goto('/source');
  const field = page.getByLabel('Add a follow-up', { exact: true });
  await field.tap();
  await page.keyboard.type('First line');
  await page.keyboard.press('Enter');
  await page.keyboard.type('and a second');
  await expect(field).toHaveValue('First line\nand a second');
  expect((await state(request)).messages).toEqual([]);

  await page.keyboard.press('Control+Enter');
  await expect
    .poll(async () => (await state(request)).messages)
    .toEqual([expect.objectContaining({ prompt: 'First line\nand a second' })]);
});

test('Return on New task breaks the line, and Run is a round button with no key on it', async ({
  page,
}) => {
  await page.goto('/');
  const field = page.getByRole('textbox', { name: 'What shall we build?' });
  await field.tap();
  await page.keyboard.type('Two');
  await page.keyboard.press('Enter');
  await page.keyboard.type('lines');
  await expect(field).toHaveValue('Two\nlines');
  await expect(page).toHaveURL('/');
  const run = page.getByRole('button', { name: 'Run', exact: true });
  await expect(run.locator('svg').filter({ visible: true })).toHaveCount(1);
  expect(await box(run)).toMatchObject({ width: 44, height: 44 });
});
