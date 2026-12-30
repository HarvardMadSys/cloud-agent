import type { Page } from '@playwright/test';
import { configure, messageBox, noUnknownCalls, taskActions } from './fixture';
import { expect, test } from './network-change';

// A phone loses its connection often: the bar says so, what is on the page stays as it was, and a
// message sent meanwhile goes once the connection is back.

const TEXT = 'Also keep the old column names.';

test.use({ viewport: { width: 390, height: 664 }, hasTouch: true, isMobile: true });
test.afterEach(noUnknownCalls);

const bar = (page: Page) => page.locator('.app-bar');
const box = (page: Page) => messageBox(page).getByLabel('Add a follow-up', { exact: true });
const waiting = (page: Page) =>
  page.locator('#agents-workspace').getByText('Waiting for connection', { exact: true });

async function send(page: Page) {
  await box(page).fill(TEXT);
  await messageBox(page).getByRole('button', { name: 'Send', exact: true }).tap();
}

test('the bar says that the phone is offline, and the task stays as it was', async ({
  context,
  page,
}) => {
  await page.goto('/source');
  await expect(taskActions(page)).toBeVisible();
  const before = await bar(page).boundingBox();
  await context.setOffline(true);
  await expect(bar(page).getByText('Offline', { exact: true })).toBeVisible({ timeout: 30_000 });
  expect(await bar(page).boundingBox()).toEqual(before);
  await expect(page.locator('#agents-workspace .opacity-60')).toHaveCSS('opacity', '1');
  await context.setOffline(false);
  await expect(bar(page).getByText('Offline', { exact: true })).toHaveCount(0, { timeout: 30_000 });
});

test('a message sent offline goes once, when the connection is back', async ({ context, page }) => {
  test.setTimeout(60_000);
  await page.goto('/source');
  await expect(box(page)).toBeEditable();
  await context.setOffline(true);
  await send(page);
  await expect(waiting(page)).toBeVisible();
  await expect(box(page)).toHaveValue('');
  // What the reader reads has the focus: no keyboard, and no ring after a tap.
  const transcript = page.getByRole('region', { name: 'Task progress' });
  await expect(transcript).toBeFocused();
  expect(await transcript.evaluate((element) => element.matches(':focus-visible'))).toBe(false);
  let sent = 0;
  page.on('request', (request) => {
    if (request.method() === 'POST' && request.url().endsWith('/messages')) sent += 1;
  });
  await context.setOffline(false);
  await expect(waiting(page)).toHaveCount(0, { timeout: 30_000 });
  await expect(page.getByText(TEXT, { exact: true }).first()).toBeVisible();
  expect(sent).toBe(1);
});

test('a message whose answer was lost goes again with the same key', async ({ page }) => {
  test.setTimeout(60_000);
  await page.goto('/source');
  await expect(box(page)).toBeEditable();
  const keys: (string | undefined)[] = [];
  await page.route('**/messages', async (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    keys.push(route.request().headers()['idempotency-key']);
    if (keys.length > 1) return route.fallback();
    await route.fetch();
    return route.abort('connectionreset');
  });
  await send(page);
  await expect.poll(() => keys.length, { timeout: 30_000 }).toBe(2);
  expect(keys[1]).toBe(keys[0]);
  await expect(waiting(page)).toHaveCount(0);
  await expect(page.locator('#agents-workspace').getByText(TEXT, { exact: true })).toHaveCount(1);
});

test('Edit puts a waiting message back in the box, and it does not go by itself', async ({
  context,
  page,
  request,
}) => {
  test.setTimeout(60_000);
  await configure(request, {});
  await page.goto('/source');
  await expect(box(page)).toBeEditable();
  await context.setOffline(true);
  await send(page);
  await expect(waiting(page)).toBeVisible();
  let sent = 0;
  page.on('request', (made) => {
    if (made.method() === 'POST' && made.url().endsWith('/messages')) sent += 1;
  });
  await page.locator('#agents-workspace').getByRole('button', { name: 'Edit', exact: true }).tap();
  await expect(box(page)).toHaveValue(TEXT);
  await expect(box(page)).toBeFocused();
  await expect(waiting(page)).toHaveCount(0);
  await context.setOffline(false);
  await expect(bar(page).getByText('Offline', { exact: true })).toHaveCount(0, { timeout: 30_000 });
  await expect(box(page)).toHaveValue(TEXT);
  expect(sent).toBe(0);
});
