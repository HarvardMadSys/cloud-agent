import { type APIRequestContext, type Page, type Route } from '@playwright/test';
import { expect, test } from './network-change';

// Opening a task is a navigation, and the page on screen stays until the
// route's own request has answered. These hold that request, and the reads,
// to see what the reader is shown meanwhile and which requests the open makes.
async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

/** Hold the requests `matches` picks until `release` is called. */
function hold(page: Page, matches: (url: URL) => boolean) {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const held: string[] = [];
  void page.route(matches, async (route: Route) => {
    held.push(route.request().url());
    await gate;
    await route.continue();
  });
  return { release, held };
}

/** The API requests the page makes from now on, as `METHOD /path?query`. */
function recordApi(page: Page) {
  const seen: string[] = [];
  page.on('request', (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith('/api/'))
      seen.push(`${request.method()} ${url.pathname}${url.search}`);
  });
  return seen;
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

test('a task opened from the sidebar replaces the one on screen at the click', async ({ page }) => {
  await page.goto('/source');
  const followUp = page.getByLabel('Add a follow-up', { exact: true });
  await expect(followUp).toBeVisible();
  const api = recordApi(page);
  const route = hold(page, (url) => url.pathname === '/other');

  const sidebar = page.locator('#agents-sidebar');
  const other = sidebar.getByRole('link', { name: 'Other conversation', exact: true });
  await other.click();

  // The route has not answered, and the previous task is already gone: its
  // title, its transcript and its composer.
  await expect(page.getByRole('heading', { level: 1, name: 'Other conversation' })).toBeVisible();
  await expect(page.getByRole('heading', { level: 1, name: 'Source conversation' })).toHaveCount(0);
  await expect(followUp).toHaveCount(0);
  const opening = page.locator('[data-task-opening]');
  await expect(opening).toBeVisible();
  await expect(opening.getByRole('status')).toHaveText('Loading task…');
  expect(route.held).toHaveLength(1);
  // The sidebar marks the row being opened, not the one the reader left.
  await expect(other).toHaveAttribute('aria-current', 'page');
  await expect(
    sidebar.getByRole('link', { name: 'Source conversation', exact: true }),
  ).not.toHaveAttribute('aria-current');
  // The task's reads went out beside the route's request, not after it.
  await expect
    .poll(() => api)
    .toEqual(
      expect.arrayContaining([
        'GET /api/v1/agent/jobs/other?include_resources=false',
        'GET /api/v1/agent/jobs/other/thread?anchor=true',
      ]),
    );

  route.release();
  await page.waitForURL('**/other');
  await expect(followUp).toBeEnabled();
  await expect(page.getByRole('heading', { level: 1, name: 'Other conversation' })).toBeVisible();
  await expect(opening).toHaveCount(0);
  // Each read once: the queue's no longer twice.
  await expect.poll(() => api.filter((line) => line.includes('/git/metadata'))).toHaveLength(1);
  for (const read of [
    'GET /api/v1/agent/jobs/other?include_resources=false',
    'GET /api/v1/agent/jobs/other/thread?anchor=true',
    'GET /api/v1/agent/threads/thread-other/messages',
  ]) {
    expect(api.filter((line) => line === read)).toHaveLength(1);
  }
});

/** Open the source conversation, and point at the other one's sidebar row. */
async function pointAtOther(page: Page) {
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  const api = recordApi(page);
  const sidebar = page.locator('#agents-sidebar');
  const row = sidebar.getByRole('link', { name: 'Other conversation', exact: true });
  const reads = () => api.filter((line) => /\/jobs\/other(\?|\/thread\?anchor)/.test(line)).sort();
  return { api, sidebar, row, reads };
}

test('a mouse resting on a row reads its task ahead, once, and the open reads it no more', async ({
  page,
  request,
}) => {
  // Changes are pushed: one made after the read ahead would drop it.
  expect((await request.post('/__fixture/config', { data: { changesLive: true } })).ok()).toBe(
    true,
  );
  const { api, sidebar, row, reads } = await pointAtOther(page);
  // The stream's hello has the page read its task again, and drops reads
  // made before it; the read ahead comes after.
  await expect.poll(() => api).toContain('GET /api/v1/agent/jobs/source?include_resources=false');

  await row.hover();
  await expect
    .poll(reads)
    .toEqual([
      'GET /api/v1/agent/jobs/other/thread?anchor=true',
      'GET /api/v1/agent/jobs/other?include_resources=false',
    ]);
  // Pointing at it again soon after reads nothing more.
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

test('without pushed changes, an open reads its task again once the read ahead has answered', async ({
  page,
}) => {
  const { api, row, reads } = await pointAtOther(page);

  await row.hover();
  await expect.poll(reads).toHaveLength(2);
  await page.waitForTimeout(400);

  // Nothing would have dropped that read had the task changed since.
  await row.click();
  await page.waitForURL('**/other');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeEnabled();
  await expect.poll(() => api.some((line) => line.includes('/jobs/other/git/metadata'))).toBe(true);
  expect(reads()).toEqual([
    'GET /api/v1/agent/jobs/other/thread?anchor=true',
    'GET /api/v1/agent/jobs/other/thread?anchor=true',
    'GET /api/v1/agent/jobs/other?include_resources=false',
    'GET /api/v1/agent/jobs/other?include_resources=false',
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
  const bubble = () => workspace.locator('p', { hasText: message }).last();
  await expect(opening.locator('p', { hasText: message })).toBeVisible();
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toHaveCount(0);
  // Reduced motion: it is there at once, without the fade.
  await expect(opening.locator('.ui-enter')).toHaveCSS('animation-name', 'none');
  const before = (await bubble().boundingBox())!;

  thread.release();
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeEnabled();
  await expect(opening).toHaveCount(0);
  // The transcript's own first message took its place, where it was.
  const after = (await bubble().boundingBox())!;
  expect(Math.abs(after.y - before.y)).toBeLessThan(2);
  expect(Math.abs(after.x - before.x)).toBeLessThan(2);
});
