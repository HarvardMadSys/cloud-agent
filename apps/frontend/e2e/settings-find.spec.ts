import { type Page } from '@playwright/test';
import { heldAdministrator, readsOf, settings, watchShifts } from './adminPages';
import { noUnknownCalls } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';

// All settings, and the field that finds one of them.

let server: SettingsServer;

test.beforeEach(async ({ page }) => {
  const { answer } = await heldAdministrator(page, 'few', { settings: settings(true) });
  for (const read of readsOf('/admin/settings')) await answer(read);
  server = new SettingsServer({ 'application/turns.max_running_per_user': { value: 9 } });
  await server.route(page);
});

test.afterEach(noUnknownCalls);

const field = (page: Page) => page.getByRole('searchbox', { name: 'Find a setting' });
const row = (page: Page, key: string) => page.locator(`[data-setting$="/${key}"]`);

test('a setting is found by its former name, edited there and opened in its place', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/admin/settings/general');
  await expect(row(page, 'site.app_name')).toBeVisible();
  await page.locator('h1').click();
  await page.keyboard.press('/');
  await expect(field(page)).toBeFocused();
  await page.keyboard.type('MCP request timeout');
  const hit = row(page, 'mcp_request_timeout_s');
  await expect(hit).toContainText('Integrations › MCP connections');
  await expect(row(page, 'site.app_name')).toBeHidden();
  await hit.getByRole('textbox').fill('45');
  await expect(page.getByRole('region', { name: 'Unsaved changes' })).toBeVisible();

  await hit.getByRole('link', { name: 'Integrations › MCP connections' }).click();
  await expect(page).toHaveURL(/\/admin\/settings\/integrations#mcp_request_timeout_s$/);
  await expect(field(page)).toHaveValue('');
  await expect(hit.getByRole('textbox')).toBeFocused();
  await expect(hit.getByRole('textbox')).toHaveValue('45');
  await expect(hit).toBeInViewport();
});

test('Back leaves the list that a chip opened', async ({ page }) => {
  await page.goto('/admin/settings');
  await page.getByRole('button', { name: 'Changed 1' }).click();
  await expect(page.getByRole('heading', { name: '1 changed' })).toBeVisible();
  await expect(row(page, 'turns.max_running_per_user')).toBeVisible();
  await page.goBack();
  await expect(page.getByRole('list', { name: 'Subjects' })).toBeVisible();
});

test('the notice of missing settings opens the list of them', async ({ page }) => {
  await page.goto('/admin/settings');
  await expect(page.getByRole('button', { name: 'To set up 1' })).toBeVisible();
  await page.getByRole('link', { name: 'Complete missing settings' }).click();
  await expect(page.getByRole('heading', { name: '1 to set up' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Account mail links' })).toBeVisible();
  await expect(row(page, 'web_base_url')).toBeVisible();
  await page.getByRole('button', { name: 'Show all' }).click();
  await expect(page).toHaveURL(/\/admin\/settings$/);
});

test('a phone has the field on the page of all settings only', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/admin/settings');
  await field(page).fill('service name');
  await row(page, 'site.app_name').getByRole('link').click();
  await expect(page).toHaveURL(/\/admin\/settings\/general#site\.app_name$/);
  await expect(row(page, 'site.app_name').getByRole('textbox')).toBeFocused();
  await expect(field(page)).toBeHidden();
});

for (const width of [390, 1440])
  test(`an address with a setting opens at it without moving the page, ${width} px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 844 });
    await watchShifts(page);
    let release = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    await page.route('**/api/admin/agent/configuration', async (route) => {
      await held;
      await route.fallback();
    });
    await page.goto('/admin/settings#alert_webhook_url');
    await expect(page.locator('[data-outline]').first()).toBeVisible();
    release();
    const found = row(page, 'alert_webhook_url');
    await expect(found.getByRole('button', { name: 'Add' })).toBeFocused();
    await expect(found).toBeInViewport();
    await settled(page.locator('body'));
    expect(await page.evaluate(() => window.layoutShifts)).toEqual([]);
  });
