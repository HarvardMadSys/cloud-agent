import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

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
