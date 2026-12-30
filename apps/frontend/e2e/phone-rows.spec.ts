import type { Locator, Page } from '@playwright/test';
import { ago, box, configure, holdDown, listButton, messageBox, noUnknownCalls } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

// What is in a phone's task list: what waits for the reader first, rows that say in words what
// their mark means, and the search and New task in reach of a thumb.

const PHONE = { width: 390, height: 720 };
const RUNNING = {
  state: 'running',
  conversation_state: 'running',
  current_attempt_id: 1,
  completed_at: null,
};
const JOBS = {
  source: { title: 'Rework the landing page for the public launch', updated_at: ago(7200) },
  other: { title: 'Upgrade the test runner', updated_at: ago(600) },
  asks: { title: 'Rounding in the invoice', ...RUNNING, updated_at: ago(120) },
  working: { title: 'Move the images to the new bucket', ...RUNNING, updated_at: ago(60) },
  failed: {
    title: 'Speed up the nightly export',
    state: 'failed',
    conversation_state: 'failed',
    updated_at: ago(300),
  },
};

test.use({ viewport: PHONE, isMobile: true, hasTouch: true });
test.beforeEach(async ({ page, request }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await configure(request, { jobs: JOBS });
  await page.route('**/v1/tasks/*/questions', (route) => {
    const asks = route.request().url().includes('asks');
    const question = {
      id: 'rounding',
      header: 'Rounding',
      question: 'Which rounding should the invoice use?',
      multiple: false,
      allow_custom: true,
      kind: null,
      options: [{ label: 'Half to even', description: '' }],
    };
    return route.fulfill({
      json: {
        job_id: asks ? 'asks' : 'working',
        attempt_id: 1,
        questions: asks ? [{ request_id: 'request-1', questions: [question] }] : [],
      },
    });
  });
});
test.afterEach(noUnknownCalls);

const list = (page: Page) => page.locator('#agents-sidebar');
const row = (page: Page, id: keyof typeof JOBS) => list(page).locator(`a[href="/${id}"]`);
const section = (page: Page, name: string) => list(page).getByRole('region', { name });
/** The tasks of a section, from the top. */
const tasks = (part: Locator) =>
  part
    .getByRole('link')
    .evaluateAll((links) => links.map((link) => link.getAttribute('href')!.slice(1)));

async function openList(page: Page) {
  await listButton(page).tap();
  await expect(list(page).getByRole('heading', { name: 'Tasks', exact: true })).toBeVisible();
  await settled(page.locator('body'));
}

test('the button says how many tasks have something for the reader, and they are first', async ({
  page,
}) => {
  await page.goto('/source');
  // Known before the list is opened, and the open task is not among them.
  await expect(listButton(page)).toHaveAccessibleName('Expand task list, 3 for you');
  await openList(page);
  await expect.poll(() => tasks(section(page, 'For you'))).toEqual(['asks', 'failed', 'other']);
  await expect.poll(() => tasks(section(page, 'Latest'))).toEqual(['working', 'source']);
  await expect(row(page, 'asks')).toContainText('Waiting for your answer');
  await expect(row(page, 'failed')).toContainText('Failed · repository · 5m');
  await expect(row(page, 'working')).toContainText('Running · repository · 1m');

  // Read, it is one of the others.
  await row(page, 'other').tap();
  await expect(messageBox(page)).toBeVisible();
  await expect(listButton(page)).toHaveAccessibleName(/, [23] for you$/);
  await openList(page);
  expect(await tasks(section(page, 'For you'))).not.toContain('other');
  await expect(row(page, 'other')).toHaveAttribute('aria-current', 'page');
});

for (const [hand, use] of Object.entries({
  'a finger': {},
  'a mouse': { viewport: { width: 720, height: 450 }, isMobile: false, hasTouch: false },
}))
  test.describe(`with ${hand}`, () => {
    test.use(use);

    for (const count of [1, 12])
      test(`the number ${count} covers neither the lines of the button nor the title`, async ({
        page,
        request,
      }) => {
        const read = { state: 'cancelled', conversation_state: 'cancelled' };
        await configure(request, {
          jobs: Object.fromEntries([
            ...['asks', 'working', 'other'].map((id) => [id, { ...read, ...JOBS.source }]),
            ...Array.from({ length: count }, (_, index) => [`failed${index}`, JOBS.failed]),
            ['failed', count === 1 ? {} : JOBS.failed],
          ]),
        });
        await page.goto('/source');
        const number = listButton(page).locator('span').last();
        await expect(number).toHaveText(/^\d+$/);
        await settled(page.locator('body'));
        const badge = await box(number);
        const lines = await listButton(page)
          .locator('path')
          .evaluate((path: SVGPathElement) => {
            const drawn = path.getBBox();
            const pen = parseFloat(getComputedStyle(path).strokeWidth) / 2;
            const { a, e } = path.getScreenCTM()!;
            return (drawn.x + drawn.width + pen) * a + e;
          });
        expect(badge.x).toBeGreaterThanOrEqual(lines);
        const title = await box(page.locator('header.app-bar h1'));
        expect(badge.x + badge.width).toBeLessThanOrEqual(title.x);
      });
  });

test('a row is a finger high, and holding it opens its menu', async ({ page }) => {
  await page.goto('/source');
  await openList(page);
  for (const id of ['asks', 'failed', 'working', 'source'] as const)
    expect((await box(row(page, id))).height).toBe(60);
  await holdDown(page, row(page, 'failed'));
  const menu = page.getByRole('menu', { name: 'More actions for Speed up the nightly export' });
  await expect(menu.getByRole('menuitem')).toHaveText([
    'Pin task',
    'Archive task',
    'Permanently delete…',
  ]);
  const at = await box(menu);
  expect(at.x).toBeGreaterThanOrEqual(0);
  expect(at.x + at.width).toBeLessThanOrEqual(PHONE.width);
  // The finger that opened it lifts over the row, which opens nothing.
  await expect(page).toHaveURL(/\/source$/);
  await page.keyboard.press('Escape');
  await expect(menu).toHaveCount(0);
});

/** A notice's mark stands level with its first line, and its button keeps a finger's size. */
async function expectLevel(page: Page, notice: Locator) {
  await settled(page.locator('[data-toasts]'));
  const [mark, line, button] = await notice.evaluate((words) => {
    const box = words.querySelector('button')!.getBoundingClientRect();
    const text = document.createTreeWalker(words, NodeFilter.SHOW_TEXT).nextNode()!;
    const range = document.createRange();
    range.selectNodeContents(text);
    const middle = ({ top, height }: DOMRect) => top + height / 2;
    const svg = words.parentElement!.querySelector('svg')!;
    return [middle(svg.getBoundingClientRect()), middle(range.getClientRects()[0]), box.height];
  });
  expect(Math.abs(mark - line)).toBeLessThanOrEqual(1);
  expect(button).toBeGreaterThanOrEqual(44);
}

test('an archive that is refused is said over the list, wherever that is scrolled', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 420 });
  let refused = false;
  await page.route('**/v1/tasks/*', (route) => {
    if (route.request().method() !== 'PATCH') return route.fallback();
    if (refused) return route.fulfill({ json: { thread_id: 'x', archived: true } });
    refused = true;
    return route.fulfill({ status: 409, json: { detail: 'The task is still being saved.' } });
  });
  await page.goto('/source');
  await openList(page);
  const last = row(page, 'source');
  await expect(last).not.toBeInViewport({ ratio: 1 });
  await last.scrollIntoViewIfNeeded();
  await holdDown(page, last);
  await page.getByRole('menuitem', { name: 'Archive task' }).tap();
  const notices = page.locator('[data-toasts]');
  const notice = notices.getByRole('alert');
  await expect(notice).toContainText('The task is still being saved.');
  const retry = notice.getByRole('button', { name: 'Retry' });
  await expect(retry).toBeInViewport({ ratio: 1 });
  await expectLevel(page, notice);
  await retry.tap();
  const done = notices.getByRole('status');
  await expect(done).toContainText('Task archived');
  await expectLevel(page, done);
});

test('the search is at the foot, with its filters over the field', async ({ page }) => {
  await page.goto('/source');
  await openList(page);
  const field = list(page).getByRole('textbox', { name: 'Search tasks' });
  const newTask = list(page).getByRole('link', { name: 'New task', exact: true });
  for (const control of [field.locator('xpath=ancestor::*[@data-search-field]'), newTask]) {
    const at = await box(control);
    expect(at.height).toBeGreaterThanOrEqual(44);
    expect(at.y).toBeGreaterThan(PHONE.height - 80);
  }
  const resting = await box(newTask);
  await field.tap();
  const close = list(page).getByRole('button', { name: 'Close search' });
  await expect(close).toBeVisible();
  await settled(page.locator('body'));
  expect(await box(close)).toEqual(resting);
  const filter = list(page).getByRole('button', { name: 'Include archived' });
  expect((await box(filter)).y).toBeLessThan(resting.y);
  await field.fill('runner');
  await expect(section(page, 'For you')).toHaveCount(0);
  await expect(list(page).locator('[data-search-result]').first()).toBeVisible();
  // The keyboard's own Search puts the keyboard away and opens nothing.
  await field.press('Enter');
  await expect(field).not.toBeFocused();
  await expect(page).toHaveURL(/\/source$/);
  await close.tap();
  await expect(section(page, 'For you')).toBeVisible();
  await expect(newTask).toBeFocused();
  await newTask.tap();
  await expect(page.locator('#new-task-prompt')).toBeVisible();
  await expect(list(page)).toHaveCount(0);
});

test('a search that was only touched is closed when the list opens again', async ({ page }) => {
  await page.goto('/source');
  await openList(page);
  await list(page).getByRole('textbox', { name: 'Search tasks' }).tap();
  await expect(list(page).getByRole('button', { name: 'Close search' })).toBeVisible();
  await page.getByRole('button', { name: 'Collapse task list', exact: true }).tap();
  await expect(list(page)).toHaveCount(0);
  await openList(page);
  await expect(list(page).getByRole('link', { name: 'New task', exact: true })).toBeVisible();
});

test('View options has the projects, New project and Archived', async ({ page }) => {
  // The archived tasks.
  await page.route('**/api/v1/tasks?*', (route) =>
    route.fulfill({ json: { sessions: [], next_cursor: null } }),
  );
  await page.goto('/source');
  await openList(page);
  const options = list(page).getByRole('button', { name: 'View options' });
  await options.tap();
  const menu = page.getByRole('menu', { name: 'View options' });
  await menu.getByRole('menuitemradio', { name: 'Project' }).tap();
  const project = list(page).getByRole('button', { name: 'repository', exact: true });
  await expect(project).toBeVisible();
  // Its own tasks are all there, also those over it.
  await expect(row(page, 'asks')).toHaveCount(2);
  // Kept in this browser.
  await page.reload();
  await openList(page);
  await expect(project).toBeVisible();

  await options.tap();
  await menu.getByRole('menuitem', { name: 'New project' }).tap();
  await expect(page.getByRole('dialog', { name: 'Create Project' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(options).toBeFocused();
  await options.tap();
  await menu.getByRole('menuitem', { name: 'Archived' }).tap();
  await expect(page).toHaveURL(/\/archived$/);
  await expect(list(page)).toHaveCount(0);
});

for (const locale of ['en', 'zh-CN']) {
  test(`nothing in the list is cut or small on a small phone (${locale})`, async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 568 });
    await page.addInitScript((value) => localStorage.setItem('agents.locale', value), locale);
    await page.goto('/source');
    await page.locator('#agents-sidebar-toggle').tap();
    await expect(row(page, 'asks')).toBeVisible();
    await settled(page.locator('body'));
    const found = await list(page)
      .locator('button, a, [data-search-field]')
      .evaluateAll((all) =>
        all
          .filter((control) => control.checkVisibility())
          .map((control) => {
            const { width, height, right } = control.getBoundingClientRect();
            return { name: control.getAttribute('aria-label'), width, height, right };
          }),
      );
    expect(found.filter(({ width, height }) => Math.min(width, height) < 44)).toEqual([]);
    expect(found.filter(({ right }) => right > 320 - 56 + 0.5)).toEqual([]);
    expect(await list(page).evaluate((node) => node.scrollWidth - node.clientWidth)).toBe(0);
  });
}
