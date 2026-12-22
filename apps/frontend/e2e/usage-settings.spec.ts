import { type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';
import {
  BUSY_ACCOUNT,
  NEW_ACCOUNT,
  routeOwnerUsage,
  type UsageRead,
} from './usageSettingsFixtures';

// Settings > Usage in the production build, at the widths where its labels,
// units and columns were cut or wrapped: beside the task list on a desktop and
// a tablet, and on a phone.

test.beforeEach(async ({ page, request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await routeOwnerUsage(page);
});
test.afterEach(async ({ request }) => {
  const state = await (await request.get('/__fixture/state')).json();
  expect(state.unknown).toEqual([]);
});

const history = (page: Page) => page.getByRole('region', { name: 'History' });
const chart = (page: Page) => page.getByRole('region', { name: /by day$/ }).first();
const row = (page: Page, id: string) => page.locator(`[data-row="${id}"]`);

async function open(page: Page, width: number) {
  await page.setViewportSize({ width, height: 800 });
  await page.goto('/settings/usage');
  await expect(row(page, 'task-c')).toBeVisible();
}

/** Where an element's text ends, which can be past the end of its box. */
const textEnd = (element: Locator) =>
  element.evaluate((node) => {
    const range = document.createRange();
    range.selectNodeContents(node);
    return range.getBoundingClientRect().right;
  });

for (const width of [1084, 768, 390]) {
  test(`keeps units, labels and columns whole at ${width}px`, async ({ page }) => {
    await open(page, width);

    // Each strip ends past its card's inner edge, so its last line does not double the border.
    const past = await page.locator('dl:has(> div > dt)').evaluateAll((strips) =>
      strips.map((strip) => {
        const card = strip.parentElement!;
        const inner = card.getBoundingClientRect().left + card.clientLeft + card.clientWidth;
        return strip.getBoundingClientRect().right - inner;
      }),
    );
    expect(past.length).toBeGreaterThan(0);
    for (const distance of past) expect(distance).toBeCloseTo(1, 1);

    // A unit stays on its number's line, set small in every tile.
    for (const label of ['Container running time', 'CPU', 'Memory']) {
      const value = history(page)
        .locator('dt', { hasText: new RegExp(`^${label}$`) })
        .locator('xpath=following-sibling::dd[1]');
      await expect(value).toHaveText(/^\d+\.\d+ (h|core-hours|GB-hours)$/);
      await expect(value.locator('span')).toHaveCSS('font-size', '13px');
      expect((await value.boundingBox())!.height).toBe(28);
    }

    // Each date is under the middle of its bar.
    const bars = await chart(page).locator('.group').all();
    const ticks = await chart(page)
      .getByText(/^Dec \d+$/)
      .all();
    let shown = 0;
    for (const [index, tick] of ticks.entries()) {
      const label = await tick.boundingBox();
      if (!label) continue;
      shown += 1;
      const bar = (await bars[index].boundingBox())!;
      const offset = label.x + label.width / 2 - (bar.x + bar.width / 2);
      expect(Math.abs(offset)).toBeLessThan(1.5);
    }
    expect(shown).toBe(width === 390 ? 4 : 7);

    // The weekdays end before the first week's cells begin.
    const heatmap = page.getByRole('region', { name: 'Activity by day' });
    const cell = (await heatmap.locator('[data-day="2026-12-10"]').boundingBox())!;
    for (const weekday of ['Mon', 'Wed', 'Fri']) {
      expect(await textEnd(heatmap.getByText(weekday, { exact: true }))).toBeLessThan(cell.x);
    }

    // When a task last ran is on one line, and nothing in a row or its heading
    // is wider than its column.
    const task = row(page, 'task-a');
    expect((await task.getByText(/^Runs in range/).boundingBox())!.height).toBe(20);
    const cut = await task.evaluate((item) =>
      [item.closest('ul')!.previousElementSibling!, item]
        .flatMap((line) => [...line.children])
        .filter((column) => column.scrollWidth > column.clientWidth)
        .map((column) => column.textContent),
    );
    expect(cut).toEqual([]);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth),
    ).toBe(0);
  });
}

test('the chart switcher is one row on a phone and scrolls to the measure chosen', async ({
  page,
}) => {
  await open(page, 390);
  const switcher = chart(page).getByRole('group', { name: 'Chart' });
  expect((await switcher.boundingBox())!.height).toBe(32);
  await switcher.getByRole('button', { name: 'Tokens' }).click();
  const memory = switcher.getByRole('button', { name: 'Memory GB-hours' });
  await expect(memory).not.toBeInViewport({ ratio: 1 });
  // On the part of it that shows, which is what a finger can reach.
  const box = (await memory.boundingBox())!;
  await page.mouse.click(box.x + 6, box.y + box.height / 2);
  await expect(memory).toHaveAttribute('aria-pressed', 'true');
  await expect(memory).toBeInViewport({ ratio: 1 });

  // The keyboard brings a cut button into view too.
  const tokens = switcher.getByRole('button', { name: 'Tokens' });
  await expect(tokens).not.toBeInViewport({ ratio: 1 });
  for (let step = 0; step < 3; step += 1) await page.keyboard.press('Shift+Tab');
  await expect(tokens).toBeFocused();
  await expect(tokens).toBeInViewport({ ratio: 1 });
  for (let step = 0; step < 3; step += 1) await page.keyboard.press('Tab');
  await expect(memory).toBeFocused();
  await expect(memory).toBeInViewport({ ratio: 1 });
});

/** The tile each answer fills. */
const FILLS: Record<UsageRead, [string, string]> = {
  containers: ['Containers', 'Total'],
  tokens: ['History', 'Tokens'],
  resources: ['History', 'Container running time'],
  context: ['Context insights', 'Tasks'],
};

/** How far down the page each heading, tile and chart now drawn begins. */
async function places(page: Page) {
  const found = await page.evaluate(() => {
    const main = document.querySelector('main')!;
    return [...main.querySelectorAll('h2, h3, dt, section > [aria-hidden].h-36')]
      .filter((node) => node.getClientRects().length > 0)
      .map((node) => {
        const section = node.closest('[aria-labelledby]')?.querySelector('h2')?.textContent;
        const name = node.matches('h2, h3, dt') ? node.textContent : 'chart';
        return [
          `${section}: ${name}`,
          Math.round(node.getBoundingClientRect().top + main.scrollTop),
        ] as const;
      });
  });
  return new Map(found);
}

for (const { width, height } of [
  { width: 1084, height: 685 },
  { width: 400, height: 800 },
]) {
  for (const [who, account] of [
    ['with containers and runs', BUSY_ACCOUNT],
    ['that has run nothing', NEW_ACCOUNT],
  ] as const) {
    for (const order of [
      ['containers', 'tokens', 'resources', 'context'],
      ['context', 'resources', 'tokens', 'containers'],
    ] as const) {
      test(`an account ${who}, ${width}px, ${order[0]} first: nothing drawn moves as answers land`, async ({
        page,
      }) => {
        const sent = new Set<UsageRead>();
        const gates = new Map<UsageRead, () => void>();
        const answers = new Map(
          order.map((read) => [read, new Promise<void>((open) => gates.set(read, open))]),
        );
        await page.unrouteAll();
        await routeOwnerUsage(page, account, (read) => {
          sent.add(read);
          return answers.get(read)!;
        });
        await page.addInitScript(() => {
          const shifts: number[] = [];
          Object.assign(window, { shifts });
          new PerformanceObserver((list) => {
            for (const entry of list.getEntries())
              shifts.push((entry as PerformanceEntry & { value: number }).value);
          }).observe({ type: 'layout-shift' });
        });
        await page.setViewportSize({ width, height });
        await page.goto('/settings/usage');
        await expect(page.getByRole('heading', { name: 'Containers' })).toBeVisible();
        await expect.poll(() => sent.size).toBe(4);
        await expect(page.getByText('You have no containers yet.')).toHaveCount(0);

        let before = await places(page);
        for (const read of order) {
          gates.get(read)!();
          const [section, label] = FILLS[read];
          await expect(
            page
              .locator('section[aria-labelledby]', {
                has: page.locator(`h2:text-is("${section}")`),
              })
              .locator('dt', { hasText: new RegExp(`^${label}$`) })
              .locator('xpath=following-sibling::dd[1]'),
          ).not.toHaveText('—');
          if (read === 'containers') await expect(history(page)).toBeVisible();
          const after = await places(page);
          // The line of states kept under the total closes up where there is no container.
          if (width === 400 && account === NEW_ACCOUNT && read === 'containers')
            before.delete('Containers: Memory now');
          for (const [name, top] of before) expect(after.get(name), name).toBe(top);
          before = after;
        }
        expect([...before.keys()]).toContain('Context insights: Composition');
        const shifted = await page.evaluate(() =>
          (window as unknown as { shifts: number[] }).shifts.reduce((sum, value) => sum + value, 0),
        );
        expect(shifted).toBeLessThan(0.01);
      });
    }
  }
}
