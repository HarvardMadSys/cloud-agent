import { type APIRequestContext } from '@playwright/test';
import { expect, test } from './network-change';

// Next serves `app/not-found.tsx` for an address no route matches. Only a
// running app shows that this page is the one served, and that it answers 404.
async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

test('an address under a page that matches nothing says so, with a way back', async ({ page }) => {
  const response = await page.goto('/settings/models/no-such-page');
  expect(response?.status()).toBe(404);
  await expect(page.getByRole('heading', { name: 'Page not found' })).toBeVisible();
  await page.getByRole('link', { name: 'Go to Agents' }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.locator('#new-task-prompt')).toBeVisible();
});
