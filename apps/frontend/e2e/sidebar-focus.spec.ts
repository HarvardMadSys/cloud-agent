import { type APIRequestContext } from '@playwright/test';
import { expect, test } from './network-change';

// Which focus shows a ring is the browser's own heuristic, so it is checked in
// a real one. Chromium leaves a clicked row without a ring, then drew one as
// soon as the reader pressed a key to scroll the page beside it.
async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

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

  // Leaving and coming back with the keyboard is keyboard focus.
  await page.keyboard.press('Tab');
  await expect(row).not.toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(row).toBeFocused();
  await expect(row).toHaveCSS('outline-style', 'solid');
});

// The search chips drew their ring as a box-shadow, which the rule for a
// clicked control did not remove.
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
      await expect(chip).toHaveCSS('box-shadow', 'none');
      await expect(chip).toHaveCSS('outline-style', 'none');
    }

    await page.keyboard.press('Shift+Tab');
    await expect(chip).not.toBeFocused();
    await page.keyboard.press('Tab');
    await expect(chip).toBeFocused();
    await expect(chip).toHaveCSS('outline-style', 'solid');
  }
});

// The confirmation a row's More menu opens drew its buttons' ring as a
// box-shadow too. Opened by a click, it puts focus on Cancel without a ring.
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
    await expect(cancel).toHaveCSS('box-shadow', 'none');
    await expect(cancel).toHaveCSS('outline-style', 'none');
  }

  // Tab moves through Delete and Close back to Cancel, each with its ring.
  for (const name of ['Permanently delete 1 task', 'Close', 'Cancel']) {
    await page.keyboard.press('Tab');
    const button = dialog.getByRole('button', { name, exact: true });
    await expect(button).toBeFocused();
    await expect(button).toHaveCSS('outline-style', 'solid');
  }
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
});
