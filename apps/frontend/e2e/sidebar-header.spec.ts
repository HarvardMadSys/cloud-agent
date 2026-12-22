import { expect, test } from './network-change';

// The sidebar's icon buttons were 24, 28, 32 and 36 px, and the Search
// tooltip wrote its shortcut as "(Ctrl + K)". Only a browser lays the buttons
// out and draws the tooltip, so both are checked here.

test.use({ viewport: { width: 1084, height: 685 } });

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await (await request.get('/__fixture/state')).json()).unknown).toEqual([]);
});

test('the sidebar’s icon buttons are one size, and Search shows its shortcut in a keycap', async ({
  page,
}) => {
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  const sidebar = page.locator('#agents-sidebar');
  const buttons = [
    sidebar.getByRole('button', { name: 'Collapse task list', exact: true }),
    sidebar.getByRole('button', { name: 'Search and filter tasks', exact: true }),
    sidebar.getByRole('button', { name: 'New project', exact: true }),
    sidebar.getByRole('link', { name: /^New task in / }).first(),
  ];
  for (const button of buttons) {
    await expect(button).toBeAttached();
    const box = (await button.boundingBox())!;
    // The 32 px the pointer hits; the hover is painted in the 28 px inside it.
    expect([box.width, box.height]).toEqual([32, 32]);
    expect(await button.evaluate((element) => getComputedStyle(element).backgroundClip)).toBe(
      'content-box',
    );
  }

  const search = buttons[1];
  await search.hover();
  const tip = page.locator('[role="tooltip"]').filter({ hasText: 'Search and filter tasks' });
  await expect(tip).toBeVisible();
  await expect(tip.locator('kbd')).toHaveText('Ctrl+K');
  await expect(tip).toHaveText('Search and filter tasks Ctrl+K');
  // The name is read once; the keys come from aria-keyshortcuts.
  await expect(search).toHaveAccessibleDescription('');
  await expect(search).toHaveAttribute('aria-keyshortcuts', 'Control+K');

  // View options is beside the search field the button opens, at the same size.
  await expect(sidebar.getByRole('button', { name: 'View options', exact: true })).toHaveCount(0);
  await search.click();
  const view = sidebar.getByRole('button', { name: 'View options', exact: true });
  const viewBox = (await view.boundingBox())!;
  expect([viewBox.width, viewBox.height]).toEqual([32, 32]);
  const field = (await sidebar.getByRole('textbox', { name: 'Search tasks' }).boundingBox())!;
  expect(viewBox.x).toBeGreaterThanOrEqual(field.x + field.width);
  expect(
    Math.abs(viewBox.y + viewBox.height / 2 - (field.y + field.height / 2)),
  ).toBeLessThanOrEqual(1);
});
