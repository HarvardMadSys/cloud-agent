// How the shared box around a table wider than its page reaches every column: its button.
import type { Page } from '@playwright/test';
import { heldAdministrator, readsOf } from './adminPages';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

test.afterEach(noUnknownCalls);

const TABLE = 'Servers table';

const settled = (page: Page, name: string) =>
  page.getByRole('region', { name }).evaluate(async (box) => {
    for (let last = -1; last !== box.scrollLeft; ) {
      last = box.scrollLeft;
      for (let frame = 0; frame < 5; frame += 1) await new Promise(requestAnimationFrame);
    }
    return box.scrollLeft;
  });

async function serversTable(page: Page, width: number) {
  await page.setViewportSize({ width, height: 760 });
  const reads = await heldAdministrator(page, 'few');
  for (const read of readsOf('/admin/servers')) await reads.answer(read);
  await page.goto('/admin/servers');
  await page.getByRole('button', { name: 'Table', exact: true }).click();
  return page.getByRole('region', { name: TABLE });
}

for (const width of [390, 700, 1084]) {
  test(`at ${width}px the button shows every part of every column of Servers`, async ({ page }) => {
    const table = await serversTable(page, width);
    await expect(table).toBeAttached();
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
      await settled(page, TABLE);
      const [from, to] = await shown();
      expect(from, 'no part of a column is passed over').toBeLessThanOrEqual(reached + 1);
      expect(to).toBeGreaterThan(reached);
      reached = to;
      expect((presses += 1)).toBeLessThan(12);
    }
    expect(presses).toBeGreaterThan(0);
    expect(reached).toBeGreaterThanOrEqual(end - 1);
    await page.getByRole('button', { name: 'Back to the first columns' }).click();
    expect(await settled(page, TABLE)).toBe(0);
  });
}

test('a window widened until the table fits leaves the focus with the table', async ({ page }) => {
  const table = await serversTable(page, 1084);
  await page.getByRole('button', { name: 'Show the remaining columns' }).focus();
  await page.setViewportSize({ width: 1600, height: 760 });
  await expect(page.getByTestId('columns-strip')).toHaveCount(0);
  await expect(table).toBeFocused();
  await page.setViewportSize({ width: 1084, height: 760 });
  await expect(page.getByTestId('columns-strip')).toBeVisible();
  await page.setViewportSize({ width: 1600, height: 760 });
  await expect(page.getByTestId('columns-strip')).toHaveCount(0);
  await expect(table).toBeFocused();
});
