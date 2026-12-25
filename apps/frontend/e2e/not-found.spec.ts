import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';
import { NO_SESSION } from './session';

test.afterEach(noUnknownCalls);

test('an address under a page that matches nothing says so, with a way back', async ({ page }) => {
  const response = await page.goto('/settings/models/no-such-page');
  expect(response?.status()).toBe(404);
  await expect(page.getByRole('heading', { name: 'Page not found' })).toBeVisible();
  const nimbo = page.getByRole('button', { name: 'Play with Nimbo' });
  // Over the title, and after the way back for Tab.
  const title = (await page.getByRole('heading', { name: 'Page not found' }).boundingBox())!;
  const drawing = (await nimbo.boundingBox())!;
  expect(drawing.y + drawing.height).toBeLessThanOrEqual(title.y);
  await page.keyboard.press('Tab');
  await expect(page.getByRole('link', { name: 'Go to tasks' })).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(nimbo).toBeFocused();
  await nimbo.click();
  await expect(nimbo).toHaveAttribute('data-mood', 'happy');
  await expect(nimbo).toHaveAttribute('data-mood', 'stormy');
  await page.getByRole('link', { name: 'Go to tasks' }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.locator('#new-task-prompt')).toBeVisible();
});

test.describe('signed out', () => {
  test.use({ storageState: NO_SESSION });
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
