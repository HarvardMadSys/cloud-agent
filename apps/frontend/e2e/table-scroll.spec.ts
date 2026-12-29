// How the shared box around a table wider than its page reaches every column: its button, and the
// scrollbar over the long table of turns.
import type { Page } from '@playwright/test';
import { heldAdministrator, readsOf } from './adminPages';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

// Playwright hides scrollbars; these tests drag one.
test.use({ launchOptions: { ignoreDefaultArgs: ['--hide-scrollbars'] } });
test.afterEach(noUnknownCalls);

const iso = (hoursAgo: number) => new Date(Date.now() - hoursAgo * 3_600_000).toISOString();
const turns = {
  next_cursor: null,
  since: iso(7 * 24),
  until: iso(0),
  runs: Array.from({ length: 40 }, (_, index) => ({
    id: `ajob_${index}`,
    title: `Session ${index}`,
    thread_id: `thread_${index}`,
    turn_no: index + 1,
    user_id: '01JF8Z6Q3V0R5K7N2M4P6T8000',
    repo: 'example/cloud-agent',
    project_name: null,
    project_repositories: [],
    runtime: 'claude-code',
    model: 'claude-sonnet-4-5-20250929',
    reasoning_effort: null,
    execution_profile: 'untrusted-kata-v1',
    state: 'succeeded',
    created_at: iso(index),
    updated_at: iso(index),
    hosts: ['runner-host-a'],
    physical_hosts: ['atlas'],
    tool_calls: index,
    resource_summary: null,
  })),
};

const settled = (page: Page, name: string) =>
  page.getByRole('region', { name }).evaluate(async (box) => {
    for (let last = -1; last !== box.scrollLeft; ) {
      last = box.scrollLeft;
      for (let frame = 0; frame < 5; frame += 1) await new Promise(requestAnimationFrame);
    }
    return box.scrollLeft;
  });

for (const width of [390, 700, 1084]) {
  test(`at ${width}px the button shows every part of every column of Sandboxes`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 760 });
    const reads = await heldAdministrator(page, 'few');
    for (const read of readsOf('/admin/sandboxes')) await reads.answer(read);
    await page.goto('/admin/sandboxes');
    const table = page.getByRole('region', { name: 'Sandboxes table' });
    await expect(table.getByRole('columnheader', { name: 'Host heartbeat' })).toBeAttached();
    /** What shows, beside a first column that stays there, in distances along the table. */
    const shown = () =>
      table.evaluate((box) => {
        const first = box.querySelector('th')!;
        const pinned = getComputedStyle(first).position === 'sticky';
        const stays = pinned ? first.getBoundingClientRect().width : 0;
        return [box.scrollLeft + stays, box.scrollLeft + box.clientWidth, box.scrollWidth];
      });
    const next = page.getByRole('button', { name: /^Show the (next|remaining) columns$/ });
    const [, first, end] = await shown();
    let reached = first;
    let presses = 0;
    while (await next.isVisible()) {
      await next.click();
      await settled(page, 'Sandboxes table');
      const [from, to] = await shown();
      expect(from, 'no part of a column is passed over').toBeLessThanOrEqual(reached + 1);
      expect(to).toBeGreaterThan(reached);
      reached = to;
      expect((presses += 1)).toBeLessThan(12);
    }
    expect(presses).toBeGreaterThan(0);
    expect(reached).toBeGreaterThanOrEqual(end - 1);
    await page.getByRole('button', { name: 'Back to the first columns' }).click();
    expect(await settled(page, 'Sandboxes table')).toBe(0);
  });
}

test('the scrollbar over the turns stays in view, drags to any column and takes the keys', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1084, height: 685 });
  const reads = await heldAdministrator(page, 'few');
  await reads.answer('settings');
  await reads.answer('queue');
  await page.route('**/api/admin/agent/runs?*', (route) => route.fulfill({ json: turns }));
  await page.goto('/admin/activity?level=turns');
  const table = page.getByRole('region', { name: 'Turns table' });
  await expect(table.getByRole('link', { name: 'Turn 1', exact: true })).toBeVisible();
  const bar = page.getByRole('scrollbar', { name: 'Scroll turns horizontally' });
  const at = () => table.evaluate((box) => box.scrollLeft);
  const far = await table.evaluate((box) => box.scrollWidth - box.clientWidth);
  await expect(bar).toHaveAttribute('aria-valuemax', String(far));
  await expect(page.getByRole('button', { name: /columns$/ })).toHaveCount(0);
  expect((await bar.boundingBox())!.y).toBeLessThan((await table.boundingBox())!.y);

  // Far down the page, at its top edge and over the rows.
  await page.locator('#agents-workspace').evaluate((element) => element.scrollTo(0, 1200));
  const place = (await bar.boundingBox())!;
  const top = (await page.locator('#agents-workspace').boundingBox())!.y;
  expect(place.y - top).toBeGreaterThanOrEqual(0);
  expect(place.y - top).toBeLessThan(10);

  // Its thumb goes to the middle, to the end, and back.
  const thumb = (place.width * place.width) / (place.width + far);
  const y = place.y + 6;
  await page.mouse.move(place.x + thumb / 2, y);
  await page.mouse.down();
  await page.mouse.move(place.x + thumb / 2 + (place.width - thumb) / 2, y, { steps: 5 });
  await expect.poll(at).toBeGreaterThan(far * 0.4);
  expect(await at()).toBeLessThan(far * 0.6);
  await expect(bar).toHaveAttribute('aria-valuenow', String(Math.round(await at())));
  await page.mouse.move(place.x + place.width + 40, y, { steps: 5 });
  await expect.poll(at).toBe(far);
  await page.mouse.move(place.x + thumb / 2, y, { steps: 5 });
  await expect.poll(at).toBeLessThan(10);
  await page.mouse.up();

  await bar.focus();
  await page.keyboard.press('End');
  await expect.poll(at).toBe(far);
  await page.keyboard.press('Home');
  await expect.poll(at).toBe(0);
  await page.keyboard.press('ArrowRight');
  await expect.poll(at).toBe(48);
  await page.keyboard.press('PageDown');
  await expect.poll(at).toBeGreaterThan(400);
  await page.keyboard.press('PageUp');
  await expect.poll(at).toBeLessThan(60);
  await page.keyboard.press('ArrowLeft');
  await expect.poll(at).toBe(0);

  // Scrolled another way, the thumb follows.
  await table.evaluate((box) => box.scrollTo({ left: 200 }));
  await expect.poll(() => bar.evaluate((track) => track.scrollLeft)).toBe(200);
});

test('a window widened until the table fits leaves the focus with the table', async ({ page }) => {
  await page.setViewportSize({ width: 1084, height: 760 });
  const reads = await heldAdministrator(page, 'few');
  for (const read of readsOf('/admin/sandboxes')) await reads.answer(read);
  await page.goto('/admin/sandboxes');
  await page.getByRole('button', { name: 'Show the remaining columns' }).focus();
  await page.setViewportSize({ width: 2400, height: 760 });
  await expect(page.getByTestId('columns-strip')).toHaveCount(0);
  const table = page.getByRole('region', { name: 'Sandboxes table' });
  await expect(table).toBeFocused();
  await page.setViewportSize({ width: 1084, height: 760 });
  await expect(page.getByTestId('columns-strip')).toBeVisible();
  await page.setViewportSize({ width: 2400, height: 760 });
  await expect(page.getByTestId('columns-strip')).toHaveCount(0);
  await expect(table).toBeFocused();
});
