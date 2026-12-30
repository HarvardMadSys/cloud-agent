import { type Page } from '@playwright/test';
import { heldAdministrator, readsOf } from './adminPages';
import { holdParts } from './buildParts';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';

const ALIAS = 'https://agent.example.org';

let server: SettingsServer;

test.beforeEach(async ({ page }) => {
  const { answer } = await heldAdministrator(page, 'few');
  for (const read of readsOf('/admin/settings/general')) await answer(read);
  server = new SettingsServer({ 'application/web_base_url': { value: ALIAS } });
  await server.route(page);
});

const bar = (page: Page) => page.getByRole('region', { name: 'Unsaved changes' });

test('the web address warns when it names another origin, and still saves', async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 1100, height: 760 });
  await page.goto('/admin/settings/general');
  const served = new URL(page.url()).origin;
  const warning = (url: string) =>
    `This console is open at ${served}, but the web address is ${url}. Sign-in callbacks and ` +
    `links in emails are built from the web address. If ${url} is not another address of ` +
    'this app, change it.';
  await expect(page.getByText(/^This console is open at/)).toHaveText(warning(ALIAS));
  await page.screenshot({ path: testInfo.outputPath('warning.png') });

  const field = page.getByRole('textbox', { name: 'Web address' });
  await expect(field).toHaveAccessibleDescription(/This console is open at/);
  const other = 'https://other.example.org';
  await field.fill(other);
  await expect(page.getByText(/^This console is open at/)).toHaveText(warning(other));
  await bar(page).getByRole('button', { name: 'Review' }).click();

  const dialog = page.getByRole('dialog', { name: 'Review 1 change' });
  await expect(dialog.getByText(warning(other))).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath('warning-review.png') });
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog).toBeHidden();
  expect(server.saved).toEqual([{ web_base_url: other }]);
  // By its id: the closed dialog's fading copy repeats the sentence for a moment.
  await expect(page.locator('#setting-web_base_url-warning')).toHaveText(warning(other));
});

test('the review has the room of its buttons before its code is there', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const parts = await holdParts(page, ['ValueReview']);
  await page.goto('/admin/settings/general');
  await page.getByRole('textbox', { name: 'Service name' }).fill('Lab Agent');
  await bar(page).getByRole('button', { name: 'Review' }).click();
  const foot = page.getByRole('dialog').locator('.border-t').last();
  // As laid out: the dialog grows as it opens, and its box on the screen with it.
  const height = () => foot.evaluate((element: HTMLElement) => element.offsetHeight);
  await expect(page.getByRole('dialog', { name: 'Review', exact: true })).toBeVisible();
  const room = await height();
  parts.release();
  await expect(page.getByRole('dialog').getByRole('button', { name: 'Save' })).toBeVisible();
  expect(await height()).toBe(room);
});

test('an address that a saved secret goes to leads to the secret', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1100, height: 760 });
  server = new SettingsServer({
    'application/github_app_id': { value: '104233' },
    'application/github_app_private_key': { configured: true },
  });
  await server.route(page);
  await page.goto('/admin/settings/integrations#github_api_url');
  await page
    .getByRole('textbox', { name: 'GitHub API address' })
    .fill('https://github.example.org/api');
  const review = bar(page).getByRole('button', { name: 'Review' });
  await review.hover();
  await expect(page.getByRole('tooltip')).toContainText(/^Enter .* again, or remove it, to change/);
  await page.screenshot({ path: testInfo.outputPath('address.png') });
  await page.getByRole('button', { name: /^Enter .* again$/ }).click();
  await expect(page.locator('#setting-github_app_private_key')).toBeFocused();
});
