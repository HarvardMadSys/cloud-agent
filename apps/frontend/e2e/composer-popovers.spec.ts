import { type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// The composer's + menu and Prompt options, its buttons' tooltips and its
// growing box, laid out by a browser. The + menu once spanned the composer
// and, below a composer high on a laptop screen, cut off its last rows;
// Prompt options opened a tray that pushed the composer and the page down;
// the Prompt options tooltip covered the project picker above it; and the box
// had the browser's resize grip and a fixed height.

const LAPTOP = { width: 1084, height: 685 };
const PHONE = { width: 404, height: 685 };
const LINE = 24;

test.beforeEach(async ({ page, request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  // Every row the menu can hold: plugins for the agent, and a repository for
  // its environment.
  await page.route('**/api/v1/agent/config', async (route) => {
    const config = await (await route.fetch()).json();
    await route.fulfill({ json: { ...config, plugin_runtimes: ['codex'] } });
  });
});

test.afterEach(async ({ request }) => {
  const state = await (await request.get('/__fixture/state')).json();
  expect(state.unknown).toEqual([]);
  expect(state.creates).toEqual([]);
});

async function box(locator: Locator) {
  const found = await locator.boundingBox();
  expect(found).not.toBeNull();
  return found!;
}

function overlaps(
  a: { x: number; y: number; width: number; height: number },
  b: { x: number; y: number; width: number; height: number },
) {
  return (
    Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x) > 0.5 &&
    Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y) > 0.5
  );
}

async function expectInWindow(page: Page, locator: Locator) {
  const { width, height } = page.viewportSize()!;
  const found = await box(locator);
  expect(found.x).toBeGreaterThanOrEqual(0);
  expect(found.y).toBeGreaterThanOrEqual(0);
  expect(found.x + found.width).toBeLessThanOrEqual(width);
  expect(found.y + found.height).toBeLessThanOrEqual(height);
}

async function newTask(page: Page) {
  await page.goto('/?repo=fixture%2Frepository');
  const field = page.getByRole('textbox', { name: 'What should the agent do?' });
  await expect(field).toBeVisible();
  await expect(page.getByRole('button', { name: 'Project: fixture/repository' })).toBeVisible();
  return field;
}

async function taskPage(page: Page) {
  await page.goto('/source');
  const field = page.getByLabel('Add a follow-up', { exact: true });
  await expect(field).toBeVisible();
  return field;
}

for (const size of [LAPTOP, PHONE, { width: 1084, height: 520 }]) {
  test(`the + menu is 280px wide on its button and in the window, its last row in reach (${size.width}x${size.height})`, async ({
    page,
  }) => {
    await page.setViewportSize(size);
    await newTask(page);
    const composer = page.locator('.ui-composer');
    const before = await box(composer);
    const plus = page.getByRole('button', { name: 'Add to message' });
    await plus.click();
    const menu = page.getByRole('menu', { name: 'Add to message' });
    await expect(menu).toBeVisible();
    const placed = await box(menu);
    expect(Math.abs(placed.width - 280)).toBeLessThan(1);
    expect(Math.abs(placed.x - (await box(plus)).x)).toBeLessThan(1);
    await expectInWindow(page, menu);
    // It opens over the page: the composer stays where it was.
    expect(await box(composer)).toEqual(before);

    // The last row, whether the menu shows it whole or scrolls to it.
    await page.keyboard.press('End');
    const last = menu.getByRole('menuitem', { name: /Environment/ });
    await expect(last).toBeFocused();
    await expect(last).toBeInViewport({ ratio: 1 });
    const lastBox = await box(last);
    expect(lastBox.y + lastBox.height).toBeLessThanOrEqual(placed.y + placed.height);
  });
}

test('on a task page the + menu opens above its button, 280px wide', async ({ page }) => {
  await page.setViewportSize(LAPTOP);
  await taskPage(page);
  const plus = page.getByRole('button', { name: 'Add to message' });
  await plus.click();
  const menu = page.getByRole('menu', { name: 'Add to message' });
  await expect(menu).toBeVisible();
  const placed = await box(menu);
  expect(Math.abs(placed.width - 280)).toBeLessThan(1);
  expect(placed.y + placed.height).toBeLessThanOrEqual((await box(plus)).y);
  await expectInWindow(page, menu);
});

for (const where of ['new task', 'task page'] as const) {
  test(`Prompt options opens beside the composer and moves nothing (${where})`, async ({
    page,
  }) => {
    await page.setViewportSize(LAPTOP);
    const field = where === 'new task' ? await newTask(page) : await taskPage(page);
    const composer = page.locator('.ui-composer');
    const options = page.getByRole('button', { name: 'Prompt options' });
    const [composerBefore, optionsBefore] = [await box(composer), await box(options)];

    await options.click();
    const panel = page.getByRole('dialog', { name: 'Prompt options' });
    await expect(panel.getByRole('button', { name: 'Improve prompt' })).toBeVisible();
    expect(await box(composer)).toEqual(composerBefore);
    expect(await box(options)).toEqual(optionsBefore);
    // On its button's side, and never over the draft or the composer.
    const placed = await box(panel);
    expect(Math.abs(placed.x - optionsBefore.x)).toBeLessThan(1);
    expect(overlaps(placed, composerBefore)).toBe(false);
    expect(overlaps(placed, await box(field))).toBe(false);
    await expectInWindow(page, panel);

    // A press elsewhere, on an empty part of the page, puts it away.
    const [x, y] = where === 'new task' ? [1064, 120] : [700, 300];
    await page.mouse.click(x, y);
    await expect(panel).toBeHidden();
    await expect(options).toHaveAttribute('aria-expanded', 'false');
  });
}

test('on New task the + and Prompt options tooltips show below, clear of the project row', async ({
  page,
}) => {
  await page.setViewportSize(LAPTOP);
  const field = await newTask(page);
  const project = page.getByRole('button', { name: 'Project: fixture/repository' });
  const branch = page.getByLabel('Branch');
  await field.click();
  for (const name of ['Add to message', 'Prompt options']) {
    const button = page.getByRole('button', { name, exact: true });
    for (let press = 0; press < 8; press += 1) {
      if (await button.evaluate((element) => element === document.activeElement)) break;
      await page.keyboard.press('Tab');
    }
    await expect(button).toBeFocused();
    const tip = page.locator('[role="tooltip"]').filter({ hasText: name });
    await expect(tip).toBeVisible();
    const [tipBox, buttonBox] = [await box(tip), await box(button)];
    expect(tipBox.y).toBeGreaterThanOrEqual(buttonBox.y + buttonBox.height);
    expect(overlaps(tipBox, await box(project))).toBe(false);
    expect(overlaps(tipBox, await box(branch))).toBe(false);
  }
});

for (const where of ['new task', 'task page'] as const) {
  test(`the box grows from one line to eight, then scrolls, with no resize grip (${where})`, async ({
    page,
  }) => {
    await page.setViewportSize(LAPTOP);
    const field = where === 'new task' ? await newTask(page) : await taskPage(page);
    expect(await field.evaluate((element) => getComputedStyle(element).resize)).toBe('none');
    const lines = (count: number) =>
      Array.from({ length: count }, (_, index) => `line ${index + 1}`).join('\n');
    const height = () => field.evaluate((element) => element.getBoundingClientRect().height);

    await field.fill('one line');
    const one = await height();
    await field.fill(lines(3));
    expect(await height()).toBeCloseTo(one + 2 * LINE, 0);
    await field.fill(lines(8));
    expect(await height()).toBeCloseTo(one + 7 * LINE, 0);
    expect(await field.evaluate((element) => element.scrollHeight > element.clientHeight)).toBe(
      false,
    );
    await field.fill(lines(12));
    expect(await height()).toBeCloseTo(one + 7 * LINE, 0);
    expect(await field.evaluate((element) => element.scrollHeight > element.clientHeight)).toBe(
      true,
    );
    await field.fill('');
    expect(await height()).toBeCloseTo(one, 0);
  });
}

test('the box eases its height over 160ms, and at once with reduced motion', async ({ page }) => {
  await page.setViewportSize(LAPTOP);
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  const field = await newTask(page);
  const motion = () =>
    field.evaluate((element) => {
      const style = getComputedStyle(element);
      return `${style.transitionProperty} ${style.transitionDuration}`;
    });
  expect(await motion()).toBe('height 0.16s');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  expect(await motion()).toMatch(/ 0s$/);
});

test('a suggestion chip starts its part of the request in the box', async ({ page }) => {
  await page.setViewportSize(LAPTOP);
  await page.route('**/api/v1/agent/insights', (route) =>
    route.fulfill({
      json: {
        avatar: null,
        focus_areas: [],
        suggestions: [
          {
            id: 'reproduction',
            title: 'Include a failure reproduction',
            reason: '2 recent requests mentioned failures without reproduction steps.',
            action:
              'Provide the triggering input, steps to reproduce, and expected versus actual behavior.',
            count: 2,
          },
        ],
      },
    }),
  );
  const field = await newTask(page);
  await field.fill('Fix the login error');
  const chip = page.getByRole('button', { name: 'Include a failure reproduction' });
  await expect(chip).toBeInViewport({ ratio: 1 });
  await chip.click();
  await expect(field).toHaveValue('Fix the login error\nSteps to reproduce: ');
  await expect(field).toBeFocused();
  await page.keyboard.type('open /login');
  await expect(field).toHaveValue('Fix the login error\nSteps to reproduce: open /login');
});
