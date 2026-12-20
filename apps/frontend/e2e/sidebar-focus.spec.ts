import { type APIRequestContext } from '@playwright/test';
import { expect, test } from './network-change';

// Which focus shows a ring is the browser's own heuristic, so it is checked in
// a real one. Chromium leaves a clicked row without a ring, then drew one as
// soon as the reader pressed a key to scroll the page beside it.
async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

test('a clicked sidebar row keeps no focus ring, and keyboard focus keeps its ring', async ({
  page,
}) => {
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  const row = page
    .locator('#agents-sidebar')
    .getByRole('link', { name: 'Other conversation', exact: true });

  await row.click();
  await page.waitForURL('**/other');
  await expect(row).toBeFocused();
  for (const key of ['PageDown', 'Escape', 'ArrowDown']) {
    await page.keyboard.press(key);
    await expect(row).toBeFocused();
    await expect(row).toHaveCSS('outline-style', 'none');
  }

  // Leaving and coming back with the keyboard is keyboard focus.
  await page.keyboard.press('Tab');
  await expect(row).not.toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(row).toBeFocused();
  await expect(row).toHaveCSS('outline-style', 'solid');
});
