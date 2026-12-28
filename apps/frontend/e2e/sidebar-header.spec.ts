import { noUnknownCalls } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

test.use({ viewport: { width: 1084, height: 685 } });

test.afterEach(noUnknownCalls);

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
  await expect(search).toHaveAccessibleDescription('');
  await expect(search).toHaveAttribute('aria-keyshortcuts', 'Control+K');

  await expect(sidebar.getByRole('button', { name: 'View options', exact: true })).toHaveCount(0);
  await search.click();
  const view = sidebar.getByRole('button', { name: 'View options', exact: true });
  // The panel slides into place: both boxes are read once it is there.
  await expect(view).toBeVisible();
  await settled(sidebar);
  const viewBox = (await view.boundingBox())!;
  expect([viewBox.width, viewBox.height]).toEqual([32, 32]);
  const field = (await sidebar.getByRole('textbox', { name: 'Search tasks' }).boundingBox())!;
  expect(viewBox.x).toBeGreaterThanOrEqual(field.x + field.width);
  expect(
    Math.abs(viewBox.y + viewBox.height / 2 - (field.y + field.height / 2)),
  ).toBeLessThanOrEqual(1);
});

test('the sidebar’s rows share their edges and marks, and a row stays tinted under its buttons', async ({
  page,
}) => {
  await page.route('**/api/v1/agent/conversations?*', async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    for (const { job } of body.conversations)
      if (job.id === 'other') Object.assign(job, { state: 'failed', conversation_state: 'failed' });
    await route.fulfill({ response, json: body });
  });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/');
  const sidebar = page.locator('#agents-sidebar');
  const row = sidebar.getByRole('link', { name: /^Other conversation/ });
  await expect(row).toBeVisible();

  // The unread dot is smaller than the failed cross; their centers are in one column.
  const center = async (mark: string) => {
    const drawing = sidebar.locator(`[data-mark="${mark}"] svg > *`);
    const box = (await drawing.boundingBox())!;
    return box.x + box.width / 2;
  };
  expect(await center('unread')).toBeCloseTo(await center('failed'), 1);

  const wrapper = row.locator('..');
  await row.hover({ position: { x: 40, y: 10 } });
  const tint = await wrapper.evaluate((element) => getComputedStyle(element).backgroundColor);
  expect(tint).not.toBe('rgba(0, 0, 0, 0)');
  const pin = wrapper.getByRole('button', { name: 'Pin task', exact: true });
  await pin.hover();
  await expect(wrapper).toHaveCSS('background-color', tint);
  // The button's own hover still shows on the tinted row.
  await expect(pin).not.toHaveCSS('background-color', tint);

  // The search row is as wide as New task above it.
  await sidebar.getByRole('button', { name: 'Search and filter tasks', exact: true }).click();
  const field = sidebar.locator('[data-search-field]', {
    has: page.getByRole('textbox', { name: 'Search tasks' }),
  });
  const newTask = (await sidebar
    .getByRole('link', { name: 'New task', exact: true })
    .boundingBox())!;
  const view = (await sidebar
    .getByRole('button', { name: 'View options', exact: true })
    .boundingBox())!;
  expect((await field.boundingBox())!.x).toBe(newTask.x);
  expect(view.x + view.width).toBe(newTask.x + newTask.width);
});
