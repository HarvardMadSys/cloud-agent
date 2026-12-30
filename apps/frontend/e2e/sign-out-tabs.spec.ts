import { type Page } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

test.afterEach(noUnknownCalls);

/** Where the tab still holds what was typed in it. */
function whereTyped(page: Page) {
  return page.evaluate(() => [
    ...Object.entries({ ...sessionStorage, ...localStorage })
      .filter(([, value]) => value.includes('secret'))
      .map(([key]) => key),
    ...[...document.querySelectorAll('textarea')]
      .filter(({ value }) => value.includes('secret'))
      .map((box) => (box.ariaHidden ? 'the measuring copy' : box.ariaLabel)),
  ]);
}

test('a sign-out leaves nothing that was typed in the other tabs', async ({ page, context }) => {
  let signedIn = true;
  await context.route('**/api/v1/session/me', (route) =>
    signedIn ? route.fallback() : route.fulfill({ status: 401, json: { detail: 'Not signed in' } }),
  );
  await context.route('**/api/v1/session/logout', (route) => {
    signedIn = false;
    return route.fulfill({ json: { ok: true } });
  });

  await page.goto('/source');
  await page.getByRole('textbox', { name: 'Add a follow-up' }).fill('A secret follow-up');
  await page.getByRole('button', { name: 'Open workspace' }).click();
  await page.getByRole('button', { name: 'New side chat', exact: true }).click();
  await page.getByRole('textbox', { name: 'Message side chat' }).fill('A secret question');
  expect(await whereTyped(page)).toHaveLength(5);

  const other = await context.newPage();
  await other.goto('/');
  await other.getByRole('button', { name: /^Account menu/ }).click();
  await other.getByRole('menuitem', { name: 'Log out', exact: true }).click();

  await expect(page.getByRole('textbox')).toHaveCount(0);
  expect(await whereTyped(page)).toEqual([]);
});
