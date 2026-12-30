import type { Page } from '@playwright/test';
import { ATTEMPT } from './contextFixture';
import {
  box,
  configure,
  messageBox,
  noUnknownCalls,
  openTaskSheet,
  openView,
  openWorkspace,
} from './fixture';
import { playbackRate, settled } from './motion';
import { expect, test } from './network-change';
import { attempt, text } from './turns';

// A phone shows a part of the task as a page over the conversation: it slides in from the right
// under the bar, and the conversation goes a part of the way with it.

const WIDTH = 393;
test.use({ viewport: { width: WIDTH, height: 720 }, isMobile: true, hasTouch: true });
test.beforeEach(async ({ page, request }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await configure(request, { attempts: [ATTEMPT] });
});
test.afterEach(noUnknownCalls);

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true });
const conversation = (page: Page) => page.locator('[data-conversation]').locator('..');
const trajectory = (page: Page) => page.locator('[data-side-pane="view"]:not([data-exit-ghost])');
const title = (page: Page) => page.getByRole('heading', { level: 1 });
const left = async (page: Page, part: 'view' | 'workspace' | 'conversation') =>
  page.evaluate((name) => {
    const found =
      name === 'conversation'
        ? document.querySelector('[data-conversation]')?.parentElement
        : [...document.querySelectorAll(`[data-side-pane="${name}"]`)].at(-1);
    return found?.getBoundingClientRect().left ?? null;
  }, part);

test('a part slides over the conversation, which goes a part of the way along', async ({
  page,
}) => {
  await page.goto('/source');
  await expect(messageBox(page)).toBeVisible();
  const sheet = await openTaskSheet(page);
  await settled(page.locator('body'));
  await playbackRate(page, 0.05);
  await sheet.getByRole('button', { name: /^trajectory/ }).tap();
  await expect(trajectory(page)).toBeVisible();
  // On its way: the page from the right edge, the conversation to the left, slower.
  await expect.poll(async () => (await left(page, 'view'))! < WIDTH).toBe(true);
  expect(await left(page, 'view')).toBeGreaterThan(0);
  await expect.poll(async () => (await left(page, 'conversation'))! < 0).toBe(true);
  expect(await left(page, 'conversation')).toBeGreaterThan(-0.31 * WIDTH);
  expect(await trajectory(page).evaluate((part) => getComputedStyle(part).opacity)).toBe('1');

  await playbackRate(page, 1);
  await settled(page.locator('body'));
  expect((await box(trajectory(page))).x).toBe(0);
  // It is back in its place, covered and out of reach.
  expect(await left(page, 'conversation')).toBe(0);
  await expect(conversation(page)).toHaveAttribute('inert', '');

  await button(page, 'Back to chat').tap();
  await settled(page.locator('body'));
  expect(await left(page, 'conversation')).toBe(0);
  await expect(conversation(page)).not.toHaveAttribute('inert', '');
  await expect(messageBox(page)).toBeVisible();
});

test('the chat stays where it was read, and its draft is kept, under a part', async ({
  page,
  request,
}) => {
  const said = Array.from({ length: 40 }, (_, n) => text(`Line ${n} of the answer.`));
  await configure(request, { attempts: [attempt(said)] });
  await page.goto('/source');
  const field = page.getByLabel('Add a follow-up', { exact: true });
  await field.fill('Not sent yet');
  const scroller = page.locator('[data-conversation]');
  await scroller.evaluate((element) => {
    element.scrollTop = 120;
  });
  const read = await scroller.evaluate((element) => element.scrollTop);
  await openWorkspace(page, 'Changes');
  await expect(title(page)).toHaveText('Changes');
  await openWorkspace(page, 'Terminal');
  await expect(title(page)).toHaveText('Terminal');
  await button(page, 'Back to chat').tap();
  await expect(field).toHaveValue('Not sent yet');
  expect(await scroller.evaluate((element) => element.scrollTop)).toBe(read);
});

test('no step shows between the page’s bar and the toolbar of the trajectory', async ({
  page,
  request,
}) => {
  const said = Array.from({ length: 40 }, (_, n) => text(`Line ${n} of the answer.`));
  await configure(request, { attempts: [attempt(said)] });
  await page.goto('/source');
  await openView(page, 'trajectory');
  await settled(page.locator('body'));
  const scroller = trajectory(page).getByRole('region', { name: 'Trajectory' }).first();
  await scroller.evaluate((node) => node.scrollTo(0, 400));
  await expect.poll(() => scroller.evaluate((node) => node.scrollTop)).toBe(400);
  const toolbar = page.getByTestId('trajectory-overview-toolbar');
  expect((await box(toolbar)).y).toBeCloseTo((await box(scroller)).y, 0);
});

test('one part takes the place of another, and Back goes to the chat', async ({ page }) => {
  await page.goto('/');
  await page.goto('/source');
  await openView(page, 'trajectory');
  await openWorkspace(page, 'Changes');
  await expect(title(page)).toHaveText('Changes');
  await expect(trajectory(page)).toHaveCount(0);
  const sheet = await openTaskSheet(page);
  await expect(sheet.getByRole('button', { name: /^Changes/ })).toHaveAttribute(
    'aria-current',
    'page',
  );
  await sheet.getByRole('button', { name: /^context/ }).tap();
  await expect(title(page)).toHaveText('context');
  await expect(page.locator('#job-workspace-pane')).toBeHidden();
  await page.goBack();
  await expect(title(page)).toHaveText('Source conversation');
  expect(new URL(page.url()).pathname).toBe('/source');
});

test('Escape closes the part, and does not stop the run', async ({ page, request }) => {
  await configure(request, {
    jobs: { source: { state: 'running', conversation_state: 'running' } },
  });
  let stopped = false;
  await page.route('**/api/v1/agent/jobs/source/cancel', (route) => {
    stopped = true;
    return route.fulfill({ json: { job_id: 'source', cancel_requested: true } });
  });
  await page.goto('/source');
  for (const open of [() => openView(page, 'trajectory'), () => openWorkspace(page, 'Changes')]) {
    await open();
    await expect(title(page)).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(title(page)).toHaveText('Source conversation');
  }
  expect(stopped).toBe(false);
});

test('a part of the workspace that takes the trajectory’s place fades in over it', async ({
  page,
}) => {
  await page.goto('/source');
  await openView(page, 'trajectory');
  const sheet = await openTaskSheet(page);
  await settled(page.locator('body'));
  await playbackRate(page, 0.05);
  await sheet.getByRole('button', { name: /^Changes/ }).tap();
  await expect(page.locator('#job-workspace-pane')).toBeVisible();
  expect(await left(page, 'workspace')).toBe(0);
  // The trajectory stays under it until it is there.
  const under = page.locator('[data-side-pane="view"][data-exit-ghost]');
  await expect(under).toHaveCount(1);
  expect(await under.evaluate((part) => part.getBoundingClientRect().left)).toBe(0);
  await playbackRate(page, 1);
  await expect(under).toHaveCount(0);
});

test('nothing moves with reduced motion', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/source');
  const sheet = await openTaskSheet(page);
  await settled(page.locator('body'));
  await playbackRate(page, 0.05);
  await sheet.getByRole('button', { name: /^trajectory/ }).tap();
  await expect(trajectory(page)).toBeVisible();
  expect(await left(page, 'view')).toBe(0);
  expect(await left(page, 'conversation')).toBe(0);
  await playbackRate(page, 1);
});
