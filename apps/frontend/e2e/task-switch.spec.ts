import { type Page } from '@playwright/test';
import { configure, emit, hold, noUnknownCalls, readNothingAhead, recordApi } from './fixture';
import { expect, test } from './network-change';

test.afterEach(noUnknownCalls);

test('a task opened from the sidebar replaces the one on screen at the click', async ({ page }) => {
  await readNothingAhead(page);
  await page.goto('/source');
  const followUp = page.getByLabel('Add a follow-up', { exact: true });
  await expect(followUp).toBeVisible();
  const api = recordApi(page);
  const thread = hold(page, (url) => url.pathname === '/api/v1/agent/jobs/other/thread');
  const routes: string[] = [];
  page.on('request', (request) => {
    // New task's is read ahead by its link, whatever is opened.
    const { pathname, searchParams } = new URL(request.url());
    if (searchParams.has('_rsc') && pathname !== '/') routes.push(request.url());
  });

  const sidebar = page.locator('#agents-sidebar');
  const other = sidebar.getByRole('link', { name: 'Other conversation', exact: true });
  await other.click();

  await expect(page.getByRole('heading', { level: 1, name: 'Other conversation' })).toBeVisible();
  await expect(page.getByRole('heading', { level: 1, name: 'Source conversation' })).toHaveCount(0);
  await expect(followUp).toHaveCount(0);
  const opening = page.locator('[data-task-opening]');
  await expect(opening).toBeVisible();
  await expect(opening.getByRole('status')).toHaveText('Loading task…');
  await expect(other).toHaveAttribute('aria-current', 'page');
  await expect(
    sidebar.getByRole('link', { name: 'Source conversation', exact: true }),
  ).not.toHaveAttribute('aria-current');
  await expect
    .poll(() => api)
    .toEqual(
      expect.arrayContaining([
        'GET /api/v1/agent/jobs/other',
        'GET /api/v1/agent/jobs/other/thread?anchor=true',
      ]),
    );

  thread.release();
  await expect(page).toHaveURL(/\/other$/);
  await expect(followUp).toBeEnabled();
  await expect(page.getByRole('heading', { level: 1, name: 'Other conversation' })).toBeVisible();
  await expect(opening).toHaveCount(0);
  // The route answers alike for every task, so the page moves without asking for it.
  expect(routes).toEqual([]);
  await expect.poll(() => api.filter((line) => line.includes('/git/metadata'))).toHaveLength(1);
  for (const read of [
    'GET /api/v1/agent/jobs/other',
    'GET /api/v1/agent/jobs/other/thread?anchor=true',
    'GET /api/v1/agent/threads/thread-other/messages',
  ]) {
    expect(api.filter((line) => line === read)).toHaveLength(1);
  }
});

async function pointAtOther(page: Page) {
  await readNothingAhead(page);
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  const api = recordApi(page);
  const sidebar = page.locator('#agents-sidebar');
  const row = sidebar.getByRole('link', { name: 'Other conversation', exact: true });
  const reads = () => api.filter((line) => /\/jobs\/other($|\/thread\?anchor)/.test(line)).sort();
  return { api, sidebar, row, reads };
}

test('a mouse resting on a row reads its task ahead, once, and the open reads it no more', async ({
  page,
  request,
}) => {
  await configure(request, { changesLive: true });
  const changes = hold(page, (url) => url.pathname === '/api/v1/agent/changes');
  const { api, sidebar, row, reads } = await pointAtOther(page);
  // The stream's hello has the page read its task again, and drops reads made before it. It is held
  // until the reads are recorded, or that read could be over before they are.
  changes.release();
  await expect.poll(() => api).toContain('GET /api/v1/agent/jobs/source');

  await row.hover();
  await expect
    .poll(reads)
    .toEqual(['GET /api/v1/agent/jobs/other', 'GET /api/v1/agent/jobs/other/thread?anchor=true']);
  await sidebar.getByRole('link', { name: 'Source conversation', exact: true }).hover();
  await row.hover();
  await page.waitForTimeout(400);
  expect(reads()).toHaveLength(2);

  await row.click();
  await page.waitForURL('**/other');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeEnabled();
  await expect.poll(() => api.some((line) => line.includes('/jobs/other/git/metadata'))).toBe(true);
  expect(reads()).toHaveLength(2);
});

test('a stream that finds nothing changed has the page read nothing again', async ({
  page,
  request,
}) => {
  // Far longer than the page has been open.
  await configure(request, { changesLive: true, changesQuietMs: 3_600_000 });
  const changes = hold(page, (url) => url.pathname === '/api/v1/agent/changes');
  const { api, row } = await pointAtOther(page);
  await expect(row).toBeVisible();
  await page.waitForTimeout(500);
  api.length = 0;

  changes.release();
  await expect.poll(async () => (await emit(request, { job: 'source' })).changeStreams).toBe(1);
  await page.waitForTimeout(1_000);
  const again = /\/(projects|conversations|jobs\/source|jobs\/source\/usage)(\?|$)/;
  expect(api.filter((line) => again.test(line))).toEqual([]);
});

test('without pushed changes, an open reads its task again once the read ahead has answered', async ({
  page,
}) => {
  const { api, row, reads } = await pointAtOther(page);

  await row.hover();
  await expect.poll(reads).toHaveLength(2);
  await page.waitForTimeout(400);

  await row.click();
  await page.waitForURL('**/other');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeEnabled();
  await expect.poll(() => api.some((line) => line.includes('/jobs/other/git/metadata'))).toBe(true);
  expect(reads()).toEqual([
    'GET /api/v1/agent/jobs/other',
    'GET /api/v1/agent/jobs/other',
    'GET /api/v1/agent/jobs/other/thread?anchor=true',
    'GET /api/v1/agent/jobs/other/thread?anchor=true',
  ]);
});

test('Run keeps the message in view as the new task’s first bubble while it loads', async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/?repo=fixture%2Frepository');
  const prompt = page.locator('#new-task-prompt');
  await expect(prompt).toBeEnabled();
  const message = 'Add a dark-mode toggle to the settings page';
  await prompt.fill(message);
  const thread = hold(page, (url) => url.pathname === '/api/v1/agent/jobs/created-1/thread');

  await page.getByRole('button', { name: 'Run', exact: true }).click();

  await page.waitForURL('**/created-1');
  const workspace = page.locator('#agents-workspace');
  const opening = page.locator('[data-task-opening]');
  await expect(workspace.getByRole('heading', { level: 1, name: message })).toBeVisible();
  const sent = '[data-sent-text]';
  const bubble = () => workspace.locator(sent, { hasText: message }).last();
  const markup = () => bubble().evaluate((node) => node.outerHTML);
  await expect(opening.locator(sent, { hasText: message })).toBeVisible();
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toHaveCount(0);
  // The message, and the outline under it once it is due: neither arrives with a movement.
  const entrances = opening.locator('.ui-enter');
  await expect(entrances).toHaveCount(2);
  for (const entrance of await entrances.all()) {
    await expect(entrance).toHaveCSS('animation-name', 'none');
  }
  const before = (await bubble().boundingBox())!;
  const drawnAs = await markup();

  thread.release();
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeEnabled();
  await expect(opening).toHaveCount(0);
  // Its fading copy (`lib/exitGhost.tsx`) holds the message too, for a moment more.
  await expect(workspace.locator(sent, { hasText: message })).toHaveCount(1);
  const after = (await bubble().boundingBox())!;
  expect(Math.abs(after.y - before.y)).toBeLessThan(2);
  expect(Math.abs(after.x - before.x)).toBeLessThan(2);
  expect(Math.abs(after.height - before.height)).toBeLessThan(2);
  expect(await markup()).toBe(drawnAs);
});
