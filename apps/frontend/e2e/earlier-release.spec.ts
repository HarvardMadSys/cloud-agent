import { expect, test } from './network-change';

test('a page whose scripts an update took away offers a reload that keeps the message', async ({
  page,
}) => {
  // The notice comes once the page has opened, before any update.
  const loaded = page.waitForResponse(
    async (response) =>
      response.url().includes('/_next/static/chunks/') &&
      (await response.text()).includes('"/deployment"'),
  );
  await page.goto('/source');
  await loaded;
  const message = page.getByRole('main').locator('textarea').first();
  await message.fill('Unsent words');
  await page.getByRole('button', { name: 'Open workspace', exact: true }).click();

  // The update: another release answers, and has none of this page's scripts.
  await page.route('**/deployment', (route) =>
    route.fulfill({ json: { version: 'b'.repeat(40) } }),
  );
  await page.route('**/_next/static/**', (route) => route.fulfill({ status: 404, body: '' }));
  const notice = page
    .getByRole('status')
    .filter({ hasText: 'This page is from an earlier version. Reload it to go on.' });
  await expect(notice).toHaveCount(0);
  await page.getByRole('tab', { name: 'Terminal', exact: true }).click();
  await expect(notice).toBeVisible();

  await page.unrouteAll();
  await notice.getByRole('button', { name: 'Reload', exact: true }).click();
  await expect(notice).toHaveCount(0);
  await expect(message).toHaveValue('Unsent words');
});
