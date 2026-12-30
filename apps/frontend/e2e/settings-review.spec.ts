import { type Page } from '@playwright/test';
import { heldAdministrator, readsOf } from './adminPages';
import { settled } from './motion';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';

const ALIAS = 'https://agent.example.org';

let server: SettingsServer;

test.beforeEach(async ({ page }) => {
  const { answer } = await heldAdministrator(page, 'few');
  for (const read of [...readsOf('/admin/settings/general'), ...readsOf('/admin/servers')])
    await answer(read);
  server = new SettingsServer({ 'application/web_base_url': { value: ALIAS } });
  await server.route(page);
  await page.route('**/api/admin/agent/compute-defaults/cloudlab', (route) =>
    route.fulfill({
      json: {
        defaults: {
          project: 'example-lab',
          duration: 24,
          node_types: ['xl170'],
          profile_project: 'example-lab',
          profile_name: 'agent-server',
          node_type_binding: 'phystype',
          ssh_username: 'operator',
        },
      },
    }),
  );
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

for (const width of [1100, 404])
  test(`the bar of a card stands over the one of the page at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 760 });
    await page.goto('/admin/settings/servers');
    await page.getByRole('textbox', { name: 'Package registry' }).fill('https://npm.example.org');
    await expect(bar(page).getByRole('button', { name: 'Review' })).toBeInViewport({ ratio: 1 });
    await page.getByRole('button', { name: 'Edit CloudLab defaults' }).click();
    await page.getByRole('textbox', { name: 'CloudLab project' }).fill('another-lab');
    const review = page.getByRole('button', { name: 'Review CloudLab defaults changes' });
    await expect(review).toBeInViewport({ ratio: 1 });
    await settled(bar(page));
    const [card, whole] = [(await review.boundingBox())!, (await bar(page).boundingBox())!];
    expect(card.y + card.height).toBeLessThanOrEqual(whole.y);
    await page.screenshot({ path: testInfo.outputPath('two-bars.png') });
  });
