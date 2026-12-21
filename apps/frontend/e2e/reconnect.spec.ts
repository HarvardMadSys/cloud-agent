import { type APIRequestContext, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// The control plane restarting, as a browser sees it: for a while the edge
// answers every API request with a 502 page of its own. The reads that fail
// keep what they show without an error of their own, the shell says once,
// over the page, that it is reconnecting, and nothing on the page moves.
async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

/** Every API request answered by the edge, not the control plane, until `end` is called. */
async function outage(page: Page) {
  const edge = (route: Parameters<Parameters<Page['route']>[1]>[0]) =>
    route.fulfill({
      status: 502,
      contentType: 'text/html',
      body: '<html><body><h1>502 Bad Gateway</h1></body></html>',
    });
  await page.route('**/api/**', edge);
  return { end: () => page.unroute('**/api/**', edge) };
}

/** Each error the task list, the page and the composer used to show of their own. */
const OWN_ERRORS = [
  'Could not load tasks',
  /could not load projects/i,
  /Refresh failed/,
  'Could not check for questions.',
  /could not load (this|the) task/i,
];

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

test('an outage shows one notice over the page, dims it in place, and clears once the server answers', async ({
  page,
}) => {
  // Waits that double up to 15 s, after the 5 quiet seconds.
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 1046, height: 685 });
  await page.goto('/source');
  const source = page.getByRole('link', { name: 'Source conversation', exact: true });
  const other = page.getByRole('link', { name: 'Other conversation', exact: true });
  const workspace = page.locator('#agents-workspace');
  await expect(source).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Add a follow-up' })).toBeVisible();
  const rowBefore = await source.boundingBox();
  const workspaceBefore = await workspace.boundingBox();

  const edge = await outage(page);
  // Opening another task reads it, and with the change stream down reads the
  // task list and its projects again: every one of them goes unanswered.
  await other.click();
  await expect(page).toHaveURL(/\/other$/);
  const notice = page.getByText('Reconnecting…', { exact: true });
  await expect(notice).toBeVisible();
  await expect(notice).toHaveCount(1);
  for (const error of OWN_ERRORS) await expect(page.getByText(error)).toHaveCount(0);
  await expect(page.locator('#agents-sidebar, #agents-workspace').getByRole('alert')).toHaveCount(
    0,
  );
  // The rows read last stay, dimmed, where they were; nothing pushed the page down.
  await expect(source).toBeVisible();
  expect(await source.boundingBox()).toEqual(rowBefore);
  expect(await workspace.boundingBox()).toEqual(workspaceBefore);
  await expect.poll(() => workspace.evaluate((node) => getComputedStyle(node).opacity)).toBe('0.6');
  // Over the page, just under the header.
  const header = (await page.getByRole('banner').boundingBox())!;
  const shown = (await notice.boundingBox())!;
  expect(shown.y).toBeGreaterThanOrEqual(header.y + header.height);
  expect(shown.y + shown.height).toBeLessThan(header.y + header.height + 48);

  await edge.end();
  await expect(notice).toHaveCount(0, { timeout: 30_000 });
  await expect(page.getByRole('textbox', { name: 'Add a follow-up' })).toBeVisible();
  await expect.poll(() => workspace.evaluate((node) => getComputedStyle(node).opacity)).toBe('1');
  for (const error of OWN_ERRORS) await expect(page.getByText(error)).toHaveCount(0);
});
