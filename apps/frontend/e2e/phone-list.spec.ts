import type { Page } from '@playwright/test';
import { EVENTS } from './contextFixture';
import { box, configure, messageBox, noUnknownCalls } from './fixture';
import { playbackRate, settled } from './motion';
import { expect, test } from './network-change';

// A phone's task list lies under the page, which slides aside to uncover it and leaves a strip of
// itself to come back by.

const PHONE = { width: 393, height: 720 };
const STRIP = 56;

test.use({ viewport: PHONE, isMobile: true, hasTouch: true });
test.beforeEach(async ({ page, request }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await configure(request, { threadEvents: { source: EVENTS } });
});
test.afterEach(noUnknownCalls);

const toggle = (page: Page) => page.getByRole('button', { name: /^Expand task list/ });
const strip = (page: Page) => page.getByRole('button', { name: 'Collapse task list', exact: true });
const list = (page: Page) => page.locator('#agents-sidebar');
const row = (page: Page, name: RegExp) => list(page).getByRole('link', { name });
const workspace = (page: Page) => page.locator('#agents-workspace');

test('the page slides aside, stays as it was, and comes back by its strip', async ({ page }) => {
  await page.goto('/source');
  const text = messageBox(page).getByLabel('Add a follow-up', { exact: true });
  await text.fill('Half a thought');
  await playbackRate(page, 0.05);
  await toggle(page).tap();
  // On its way, and the list is there from the start.
  await expect(row(page, /^Source conversation/)).toBeVisible();
  const under = await box(list(page));
  expect(under.x).toBe(0);
  await expect.poll(async () => (await box(workspace(page))).x).toBeGreaterThan(0);
  expect((await box(workspace(page))).x).toBeLessThan(PHONE.width - STRIP);

  await playbackRate(page, 1);
  await settled(page.locator('body'));
  expect((await box(workspace(page))).x).toBe(PHONE.width - STRIP);
  expect((await box(list(page))).width).toBe(PHONE.width - STRIP);
  await expect(list(page).getByRole('heading', { name: 'Tasks' })).toBeFocused();

  // The strip leads back and presses nothing of the page.
  const back = await box(strip(page));
  expect([back.x, back.width]).toEqual([PHONE.width - STRIP, STRIP]);
  await strip(page).tap();
  await settled(page.locator('body'));
  expect((await box(workspace(page))).x).toBe(0);
  await expect(toggle(page)).toBeFocused();
  await expect(text).toHaveValue('Half a thought');
  await expect(list(page)).toHaveCount(0);
});

test('turned back halfway, the page goes back from where it is', async ({ page }) => {
  await page.goto('/source');
  await expect(messageBox(page)).toBeVisible();
  await playbackRate(page, 0.05);
  await toggle(page).tap();
  await expect.poll(async () => (await box(workspace(page))).x).toBeGreaterThan(40);
  const reached = (await box(workspace(page))).x;
  await page.keyboard.press('Escape');
  const after = (await box(workspace(page))).x;
  expect(after).toBeLessThan(reached + 60);
  expect(after).toBeGreaterThan(0);
  await playbackRate(page, 1);
  await settled(page.locator('body'));
  expect((await box(workspace(page))).x).toBe(0);
});

test('a task chosen on New task comes back in the strip’s place, not New task again', async ({
  page,
}) => {
  await page.goto('/');
  const prompt = page.locator('#new-task-prompt');
  await expect(prompt).toBeVisible();
  await toggle(page).tap();
  await settled(page.locator('body'));
  // The route answers when the test says so.
  let answer = () => {};
  const held = new Promise<void>((resolve) => (answer = resolve));
  await page.route(/\/source\?_rsc=/, async (route) => {
    await held;
    await route.continue();
  });
  await row(page, /^Source conversation/).tap();
  await expect(prompt).toHaveCount(0);
  await expect(page.locator('.app-bar').getByText('Source conversation')).toBeVisible();
  await settled(workspace(page).locator('..'));
  expect((await box(workspace(page))).x).toBe(0);
  // The outline's message box is the task's own.
  const outlined = await box(page.locator('[data-task-opening] .ui-composer'));
  answer();
  await expect(messageBox(page)).toBeVisible();
  await settled(page.locator('body'));
  expect(await box(page.locator('[data-composer-dock] .ui-composer'))).toEqual(outlined);
  // Back leads to New task, not to the outline of the task just left.
  await page.goBack();
  await expect(prompt).toBeVisible();
});

test('New task, tapped while a task is on its way, is there at once', async ({ page }) => {
  await page.goto('/');
  const prompt = page.locator('#new-task-prompt');
  await expect(prompt).toBeVisible();
  await page.route(/\/source\?_rsc=/, () => {});
  await toggle(page).tap();
  await row(page, /^Source conversation/).tap();
  await expect(prompt).toHaveCount(0);
  await toggle(page).tap();
  await list(page).getByRole('link', { name: 'New task', exact: true }).tap();
  await expect(prompt).toBeVisible();
  await expect.poll(() => new URL(page.url()).pathname).toBe('/');
});

test.describe('with reduced motion', () => {
  test.use({ contextOptions: { reducedMotion: 'reduce' } });

  test('the page stands aside at once', async ({ page }) => {
    await page.goto('/source');
    await expect(messageBox(page)).toBeVisible();
    await toggle(page).tap();
    await expect(strip(page)).toBeVisible();
    expect((await box(workspace(page))).x).toBe(PHONE.width - STRIP);
    await strip(page).tap();
    await expect(strip(page)).toHaveCount(0);
    expect((await box(workspace(page))).x).toBe(0);
    await expect(list(page)).toHaveCount(0);
  });
});
