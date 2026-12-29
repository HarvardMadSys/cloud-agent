import { type Page, type Request } from '@playwright/test';
import { holdParts, part } from './buildParts';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';
import { NO_SESSION, signedInState } from './session';

test.afterEach(noUnknownCalls);

const UNKNOWN = '/settings/models/no-such-page';

const isItsFile = (request: Request) =>
  part('PageNotFound').some((file) => request.url().endsWith(file));

/** Resolves once the page has drawn what it knows by now. */
const drawn = (page: Page) =>
  page.evaluate(() => new Promise((done) => requestAnimationFrame(() => setTimeout(done, 100))));

/** What the server drew stays until the code of the screen is there. */
async function expectNotFound(page: Page) {
  await expect(page.getByRole('heading', { name: 'Page not found' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Go to tasks' })).toHaveAttribute('href', '/');
}

/** The screen is a file of its own (`app/not-found.tsx`), so it must not need that file to show. */
function testWithoutItsFile() {
  test.describe('in a browser without scripts', () => {
    test.use({ javaScriptEnabled: false });

    test('an unknown address says so', async ({ page }) => {
      await page.goto(UNKNOWN);
      await expectNotFound(page);
    });
  });

  test('an unknown address says so while the file of its screen stalls', async ({ page }) => {
    const parts = await holdParts(page, ['PageNotFound']);
    await page.goto(UNKNOWN, { waitUntil: 'commit' });
    await expect.poll(parts.caught).toBeGreaterThan(0);
    await drawn(page);
    await expectNotFound(page);
    parts.release();
    // It sets the title, so its buttons work from here.
    await expect(page).toHaveTitle(/^Page not found/);
    const nimbo = page.getByRole('button', { name: 'Play with Nimbo' });
    await nimbo.click();
    await expect(nimbo).toHaveAttribute('data-mood', 'happy');
  });

  test('an unknown address says so when the file of its screen fails', async ({ page }) => {
    const { release, refuse } = await holdParts(page, ['PageNotFound']);
    refuse(true);
    release();
    const failed = page.waitForEvent('requestfailed', isItsFile);
    await page.goto(UNKNOWN);
    await failed;
    await drawn(page);
    await expectNotFound(page);
    await page.getByRole('link', { name: 'Go to tasks' }).click();
    await expect(page).toHaveURL(/\/$/);
  });
}

testWithoutItsFile();

test('an address under a page that matches nothing says so, with a way back', async ({ page }) => {
  const response = await page.goto(UNKNOWN);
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

  testWithoutItsFile();

  test('a mistyped address says the page was not found, without asking to sign in', async ({
    page,
  }) => {
    await page.goto('/this-page-does-not-exist');
    await expect(page.getByRole('heading', { name: 'Page not found' })).toBeVisible();
    await expect(page).toHaveURL(/\/this-page-does-not-exist$/);
    await expect(page.getByRole('link', { name: 'Go to tasks' })).toHaveAttribute('href', '/');
  });
});

test('a page that is found does not download the not-found screen', async ({ page }) => {
  const asked: string[] = [];
  page.on('request', (request) => {
    if (isItsFile(request)) asked.push(request.url());
  });
  await page.goto('/');
  await expect(page.locator('#new-task-prompt')).toBeVisible();
  expect(asked).toEqual([]);
});

// The dictionary is most often there before the file of the screen, so the app draws in Chinese
// over what the server drew: any English from the server would be a mismatch.
for (const [who, session] of [
  ['signed in', 'as-browser-owner'],
  ['signed out', 'ended'],
]) {
  test.describe(`in Chinese, ${who}`, () => {
    test.use({
      locale: 'zh-CN',
      storageState: async ({ baseURL }, provide) => provide(signedInState(baseURL!, session)),
    });

    test('the server says in Chinese that an address is unknown', async ({ page }) => {
      const mismatches: string[] = [];
      page.on('pageerror', (error) => mismatches.push(error.message));
      if (session === 'ended') {
        await page.route('**/api/v1/session/me', (route) =>
          route.fulfill({ status: 401, json: { detail: 'Not signed in' } }),
        );
      }
      const parts = await holdParts(page, ['PageNotFound']);
      await page.goto(UNKNOWN, { waitUntil: 'commit' });
      await expect.poll(parts.caught).toBeGreaterThan(0);
      await page.waitForTimeout(500);
      await expect(page.getByRole('heading', { name: '未找到页面' })).toBeVisible();
      await expect(page.getByRole('link', { name: '前往任务' })).toBeVisible();
      parts.release();
      await expect(page).toHaveTitle(/^未找到页面/);
      await expect(page.getByRole('button', { name: '和 Nimbo 玩一会儿' })).toBeVisible();
      expect(mismatches).toEqual([]);
    });
  });
}
