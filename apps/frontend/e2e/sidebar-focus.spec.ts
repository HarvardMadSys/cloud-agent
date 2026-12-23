import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

test.afterEach(noUnknownCalls);

test('a clicked sidebar row keeps no focus ring, and keyboard focus keeps its ring', async ({
  page,
}) => {
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  const row = page
    .locator('#agents-sidebar')
    .getByRole('link', { name: 'Other conversation', exact: true });

  await row.click();
  await page.waitForURL('**/other');
  await expect(row).toBeFocused();
  for (const key of ['PageDown', 'Escape', 'ArrowDown']) {
    await page.keyboard.press(key);
    await expect(row).toBeFocused();
    await expect(row).toHaveCSS('outline-style', 'none');
  }

  await page.keyboard.press('Tab');
  await expect(row).not.toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(row).toBeFocused();
  await expect(row).toHaveCSS('outline-style', 'solid');
});

/** The hairline of a pressed chip and no other shadow, since a focus ring can be drawn as one. */
const HAIRLINE_ALONE =
  'rgb(255, 255, 255) 0px 0px 0px 0px inset, rgb(228, 228, 231) 0px 0px 0px 1px inset, rgba(0, 0, 0, 0) 0px 0px 0px 0px';

test('a clicked search chip keeps no focus ring, and keyboard focus keeps its ring', async ({
  page,
}) => {
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  const sidebar = page.locator('#agents-sidebar');
  await sidebar.getByRole('button', { name: 'Search and filter tasks', exact: true }).click();

  for (const name of ['Search scope', 'Include archived']) {
    const chip = sidebar.getByRole('button', { name, exact: true });
    await chip.click();
    await expect(chip).toHaveAttribute('aria-pressed', 'true');
    await expect(chip).toBeFocused();
    for (const key of ['PageDown', 'ArrowDown']) {
      await page.keyboard.press(key);
      await expect(chip).toBeFocused();
      await expect(chip).toHaveCSS('box-shadow', HAIRLINE_ALONE);
      await expect(chip).toHaveCSS('outline-style', 'none');
    }

    await page.keyboard.press('Shift+Tab');
    await expect(chip).not.toBeFocused();
    await page.keyboard.press('Tab');
    await expect(chip).toBeFocused();
    await expect(chip).toHaveCSS('outline-style', 'solid');
  }
});

test('a delete confirmation opened by a click keeps no focus ring, and keyboard focus keeps its ring', async ({
  page,
}) => {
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
  await expect(cancel).toBeFocused();
  for (const key of ['PageDown', 'ArrowDown']) {
    await page.keyboard.press(key);
    await expect(cancel).toBeFocused();
    // The button's own soft shadow has no spread; a ring drawn as a shadow does.
    await expect(cancel).not.toHaveCSS('box-shadow', / 0px 0px 0px [1-9]/);
    await expect(cancel).toHaveCSS('outline-style', 'none');
  }

  for (const name of ['Permanently delete 1 task', 'Cancel']) {
    await page.keyboard.press('Tab');
    const button = dialog.getByRole('button', { name, exact: true });
    await expect(button).toBeFocused();
    await expect(button).toHaveCSS('outline-style', 'solid');
  }
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
});

test.describe('with a finger', () => {
  test.use({ hasTouch: true });

  test('Close in the search lies over neither the field nor the view menu', async ({ page }) => {
    await page.goto('/source');
    await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
    const sidebar = page.locator('#agents-sidebar');
    await sidebar.getByRole('button', { name: 'Search and filter tasks', exact: true }).click();
    const box = async (role: 'button' | 'textbox', name: string) =>
      (await sidebar.getByRole(role, { name, exact: true }).boundingBox())!;
    const field = await box('textbox', 'Search tasks');
    const close = await box('button', 'Close search');
    const view = await box('button', 'View options');
    expect(close.width).toBeGreaterThanOrEqual(44);
    expect(close.x - (field.x + field.width)).toBeGreaterThan(-0.01);
    expect(view.x - (close.x + close.width)).toBeGreaterThan(-0.01);
  });
});
