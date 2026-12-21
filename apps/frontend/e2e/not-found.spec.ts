import { type APIRequestContext } from '@playwright/test';
import { expect, test } from './network-change';
import { NO_SESSION } from './session';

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
  await page.getByRole('link', { name: 'Go to tasks' }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.locator('#new-task-prompt')).toBeVisible();
});

test.describe('signed out', () => {
  test.use({ storageState: NO_SESSION });
  // Every one-segment address reaches the task page, which needs a session; a
  // mistyped one used to send the visitor to sign in for a task that is not there.
  test.beforeEach(async ({ page }) => {
    await page.route('**/api/v1/session/me', (route) =>
      route.fulfill({ status: 401, json: { detail: 'Not signed in' } }),
    );
  });

  test('a mistyped address says the page was not found, without asking to sign in', async ({
    page,
  }) => {
    await page.goto('/this-page-does-not-exist');
    await expect(page.getByRole('heading', { name: 'Page not found' })).toBeVisible();
    await expect(page).toHaveURL(/\/this-page-does-not-exist$/);
    await expect(page.getByRole('link', { name: 'Go to tasks' })).toHaveAttribute('href', '/');
  });
});
