import { type Page } from '@playwright/test';
import { routeAdmin } from './adminTabFixtures';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

// A list of five pages, left by a row of its fourth: Back, and the link over the heading of the
// page it opened, return to that row. A reload in between empties what the console keeps in memory,
// as any change made in it does, so the pages are read again.

const DAY = 86_400_000;
const NOW = Date.UTC(2026, 11, 20, 12);
const iso = (time: number) => new Date(time).toISOString();
/** The row opened, whose page `routeAdmin` answers. */
const OPENED = 170;
const tasks = Array.from({ length: 250 }, (_, at) => ({
  thread_id: at === OPENED ? 'thread_1' : `listed_${at}`,
  title: `Task ${at}`,
  user_id: `user_${at % 7}`,
  repo: 'example/cloud-agent',
  project_name: null,
  project_repositories: [],
  created_at: iso(NOW - DAY),
  last_activity_at: iso(NOW - at * 1_000),
  last_matching_turn_at: iso(NOW - at * 1_000),
  archived_at: null,
  deleted_at: null,
  state: 'idle',
  turn_count: 3,
  latest_job_id: `latest_${at}`,
  latest_turn_no: 3,
  latest_turn_state: 'failed',
  latest_runtime: 'claude-code',
  latest_model: 'claude-sonnet-4-5-20250929',
}));

/**
 * Answers the list; `ready` holds the answer that begins with a row. Which answers were asked for,
 * by the first row of each: of the failed tasks, since the console reads the others ahead.
 */
async function answerTasks(page: Page, ready: (from: number) => Promise<void> = async () => {}) {
  await routeAdmin(page);
  const asked: number[] = [];
  await page.route('**/api/admin/agent/conversations?*', async (route) => {
    const query = new URL(route.request().url()).searchParams;
    const from = Number(query.get('cursor') ?? 0);
    if (query.get('state') === 'failed') asked.push(from);
    await ready(from);
    // The page may have left, and its request with it.
    await route
      .fulfill({
        json: {
          conversations: tasks.slice(from, from + 50),
          next_cursor: from + 50 < tasks.length ? String(from + 50) : null,
          since: iso(NOW - 7 * DAY),
          until: iso(NOW),
        },
      })
      .catch(() => undefined);
  });
  return asked;
}

const rows = (page: Page) => page.getByRole('table', { name: 'Tasks' }).getByRole('rowheader');
const opened = (page: Page) => page.getByRole('link', { name: `Task ${OPENED}`, exact: true });
const wayBack = (page: Page) => page.getByRole('link', { name: 'Tasks', exact: true });
const top = async (page: Page) => (await opened(page).boundingBox())!.y;

/** Opens the task on the fourth page of the failed ones. How far down its row was. */
async function openTask(page: Page) {
  await page.goto('/admin/activity?days=7&state=failed');
  for (const count of [100, 150, 200]) {
    await page.getByRole('button', { name: 'Show more tasks' }).click();
    await expect(rows(page)).toHaveCount(count);
  }
  await opened(page).scrollIntoViewIfNeeded();
  const before = await top(page);
  await opened(page).click();
  await expect(wayBack(page)).toBeVisible();
  return before;
}

async function isBack(page: Page, before: number) {
  await expect(opened(page)).toBeFocused();
  await isInPlace(page, before);
}

async function isInPlace(page: Page, before: number) {
  await expect(page).toHaveURL('/admin/activity?days=7&state=failed');
  await expect(rows(page)).toHaveCount(200);
  expect(Math.abs((await top(page)) - before)).toBeLessThan(2);
}

test.afterEach(noUnknownCalls);

for (const [name, viewport] of [
  ['desktop', { width: 1440, height: 900 }],
  ['phone', { width: 390, height: 844 }],
] as const)
  test.describe(name, () => {
    test.use({ viewport, hasTouch: name === 'phone' });

    test('the link over the heading returns to the row, as Back does', async ({ page }) => {
      const asked = await answerTasks(page);
      const before = await openTask(page);
      const entries = await page.evaluate(() => window.history.length);
      await wayBack(page).click();
      await isBack(page, before);
      expect(await page.evaluate(() => window.history.length)).toBe(entries);

      // From there the browser's Forward and Back do the same, now with every page to read again.
      await page.goForward();
      await page.reload();
      await expect(wayBack(page)).toBeVisible();
      asked.length = 0;
      await page.goBack();
      await isBack(page, before);
      expect(asked).toEqual([0, 50, 100, 150]);
      await page.goForward();
      await page.reload();
      await wayBack(page).click();
      await isBack(page, before);
    });
  });

test('a double press on the link goes back once', async ({ page }) => {
  await answerTasks(page);
  await page.goto('/admin/activity');
  const before = await openTask(page);
  await wayBack(page).dblclick();
  // The second press may meet the list, and take the focus off its row.
  await isInPlace(page, before);
  // Where a second step back would have ended.
  await page.goBack();
  await expect(page).toHaveURL('/admin/activity');
});

test('the link opens the list in a tab that came from elsewhere, and in another tab', async ({
  page,
  context,
}) => {
  await answerTasks(page);
  await page.goto('/admin/sessions/thread_1');
  await expect(wayBack(page)).toHaveAttribute('href', '/admin/activity');
  await wayBack(page).click();
  await expect(page).toHaveURL('/admin/activity');
  await expect(rows(page)).toHaveCount(50);
  await expect(page.locator('body')).toBeFocused();

  await openTask(page);
  const other = context.waitForEvent('page');
  await wayBack(page).click({ modifiers: ['ControlOrMeta'] });
  await expect(await other).toHaveURL(/\/admin\/activity\?.*state=failed/);
  await expect(page).toHaveURL(/\/admin\/sessions\/thread_1/);
});

test('another visit of the list between leaves the row and the pages to return to', async ({
  page,
}) => {
  const asked = await answerTasks(page);
  const before = await openTask(page);
  await page.goto('/admin/activity?days=7&state=failed');
  await expect(rows(page)).toHaveCount(50);
  expect(asked.slice(4)).toEqual([0]);
  await page.getByRole('link', { name: 'Task 3', exact: true }).focus();
  await page.goto('/admin/agents');
  await page.goBack();
  await expect(rows(page)).toHaveCount(50);
  await page.goBack();
  await expect(wayBack(page)).toBeVisible();
  await page.goBack();
  await isBack(page, before);
});

test('a page that does not come holds the others for a second, and then only its own rows', async ({
  page,
}) => {
  let answer = () => {};
  const held = new Promise<void>((resolve) => {
    answer = resolve;
  });
  let slow = false;
  const asked = await answerTasks(page, (from) =>
    slow && from === 100 ? held : Promise.resolve(),
  );
  const before = await openTask(page);
  await page.reload();
  await expect(wayBack(page)).toBeVisible();
  slow = true;
  asked.length = 0;
  await wayBack(page).click();
  await expect.poll(() => asked).toEqual([0, 50, 100]);
  expect(await rows(page).count()).toBe(0);
  await expect(rows(page)).toHaveCount(100);
  // The row may be on a page not read yet, so none takes its place.
  await expect(page.getByRole('table', { name: 'Tasks' })).toBeFocused();
  await expect(page.getByRole('button', { name: 'Loading…' })).toBeVisible();
  answer();
  await isBack(page, before);
});

test('other filters chosen after the return are read from their first page alone', async ({
  page,
}) => {
  await answerTasks(page);
  await openTask(page);
  const later: string[] = [];
  page.on('request', (request) => {
    const query = new URL(request.url()).searchParams;
    if (query.has('cursor') && !query.has('state')) later.push(request.url());
  });
  await wayBack(page).click();
  await expect(opened(page)).toBeFocused();
  await page.getByRole('button', { name: 'All', exact: true }).click();
  await expect(page).toHaveURL('/admin/activity');
  await expect(rows(page)).toHaveCount(50);
  await expect(page.getByRole('table', { name: 'Tasks' })).not.toHaveAttribute('aria-busy', 'true');
  expect(later).toEqual([]);
});
