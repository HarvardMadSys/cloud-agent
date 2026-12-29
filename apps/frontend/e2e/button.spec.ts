import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';
import { routeSettings } from './settingsFixtures';

test.afterEach(noUnknownCalls);

test('while a task is deleted, the pressed button keeps its colour and Cancel greys', async ({
  page,
}) => {
  await page.route('**/api/v1/agent/sessions/delete', () => {}); // Never answered.
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  const sidebar = page.locator('#agents-sidebar');
  await sidebar.getByRole('link', { name: 'Other conversation', exact: true }).hover();
  await sidebar
    .getByRole('button', { name: 'More actions for Other conversation', exact: true })
    .click();
  await page.getByRole('menuitem', { name: 'Permanently delete…', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Permanently delete this task?' });
  const cancel = dialog.getByRole('button', { name: 'Cancel', exact: true });
  const remove = dialog.getByRole('button', { name: 'Permanently delete 1 task', exact: true });
  await expect(cancel).toHaveCSS('opacity', '1');
  const red = await remove.evaluate((button) => getComputedStyle(button).backgroundColor);

  await remove.click();
  const deleting = dialog.getByRole('button', { name: 'Deleting…', exact: true });
  await expect(deleting).toBeFocused();
  await expect(deleting).toHaveCSS('background-color', red);
  await expect(cancel).toHaveCSS('opacity', '0.5');
});

test('Enter in a field sends nothing more while its form’s button waits', async ({ page }) => {
  await routeSettings(page);
  let sent = 0;
  await page.route('**/api/v1/agent/memories**', (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    sent += 1; // Never answered.
  });
  await page.goto('/settings/memory');
  const field = page.getByRole('textbox', { name: 'New memory', exact: true });
  await field.fill('Tests run with pnpm.');
  await field.press('Enter');
  const add = page
    .locator('form', { has: field })
    .getByRole('button', { name: 'Add', exact: true });
  await expect(add).toHaveAttribute('aria-disabled', 'true');
  await expect(field).toBeFocused();
  await field.press('Enter');
  await field.press('Enter');
  await expect(field).toHaveValue('Tests run with pnpm.');
  await expect(page).toHaveURL(/\/settings\/memory$/);
  expect(sent).toBe(1);
});
