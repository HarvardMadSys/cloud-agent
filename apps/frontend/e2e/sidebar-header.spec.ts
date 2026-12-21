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
    sidebar.getByRole('button', { name: 'Search tasks', exact: true }),
    sidebar.getByRole('button', { name: 'View options', exact: true }),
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
  const tip = page.locator('[role="tooltip"]').filter({ hasText: 'Search tasks' });
  await expect(tip).toBeVisible();
  await expect(tip.locator('kbd')).toHaveText('Ctrl+K');
  await expect(tip).toHaveText('Search tasks Ctrl+K');
  // The name is read once; the keys come from aria-keyshortcuts.
  await expect(search).toHaveAccessibleDescription('');
  await expect(search).toHaveAttribute('aria-keyshortcuts', 'Control+K');
});
