import { type Page } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

test.afterEach(noUnknownCalls);
test.use({ timezoneId: 'America/New_York' });
// Noon on a day that is nothing special to Nimbo: at night its nightcap is a trick found too.
test.beforeEach(async ({ page }) => {
  await page.clock.install({ time: new Date('2026-06-16T12:00:00-04:00') });
});

/** What Nimbo keeps of the fixture account's tricks (`nimbo/found.ts`). */
const KEY = 'agents.nimbo.tricks.browser-owner';

async function arrive(page: Page) {
  await page.goto('/');
  // The controls come with the choices, and Nimbo's place depends on them.
  await expect(page.getByRole('button', { name: 'Agent, model and reasoning' })).toBeVisible();
  const nimbo = page.getByRole('button', { name: 'Play with Nimbo' });
  await expect(nimbo).toBeVisible();
  await settled(page.locator('body'));
  const box = (await nimbo.boundingBox())!;
  return { nimbo, x: box.x + box.width / 2, y: box.y + box.height / 2 };
}

const found = (page: Page) =>
  page.evaluate((key) => Object.keys(JSON.parse(localStorage.getItem(key) ?? '{}')), KEY);

/**
 * Pokes Nimbo until it has noted the poke: what notes it comes a moment after the page. The pokes
 * are far enough apart that none is a spin, and that they bring no rain.
 */
async function poke(page: Page, x: number, y: number) {
  await expect(async () => {
    await page.mouse.click(x, y);
    expect(await found(page)).toContain('poke');
  }).toPass({ intervals: [1_200] });
}

const tricks = (page: Page) => page.getByRole('list', { name: 'Tricks' });

test('a trick done on New task is found in Settings, and the others tell nothing', async ({
  page,
}) => {
  await page.goto('/settings/my-settings');
  await expect(tricks(page)).toBeVisible();
  await expect(page.getByText(/^0 of \d+ found$/)).toBeVisible();
  await expect(tricks(page).getByText('A poke')).toHaveCount(0);

  const { x, y } = await arrive(page);
  await poke(page, x, y);
  // Kept as the name of the trick and the day, and nothing else.
  const kept = await page.evaluate((key) => localStorage.getItem(key), KEY);
  expect(kept).toMatch(/^\{"poke":"\d{4}-\d{2}-\d{2}"\}$/);

  await page.goto('/settings/my-settings');
  await expect(page.getByText(/^1 of \d+ found$/)).toBeVisible();
  const tiles = tricks(page).getByRole('listitem');
  await expect(tiles.filter({ hasText: 'A poke' })).toHaveCount(1);
  const all = await tiles.count();
  await expect(tiles.filter({ hasText: 'Not found yet' })).toHaveCount(all - 1);
  // A picture, which no pointer or key can press.
  await expect(tricks(page).getByRole('button')).toHaveCount(0);
});

test('the tiles stand three in a row on the narrowest phone, and nothing is cut', async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await page.goto('/settings/my-settings');
  await tricks(page).scrollIntoViewIfNeeded();
  const boxes = await tricks(page)
    .getByRole('listitem')
    .evaluateAll((tiles) => tiles.map((tile) => tile.getBoundingClientRect().toJSON()));
  expect(new Set(boxes.slice(0, 3).map(({ top }) => top)).size).toBe(1);
  expect(boxes[3].top).toBeGreaterThan(boxes[0].top);
  for (const { left, right } of boxes) {
    expect(left).toBeGreaterThanOrEqual(0);
    expect(right).toBeLessThanOrEqual(320);
  }
  const scrolls = await page.evaluate(
    () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
  );
  expect(scrolls).toBe(false);
});

test.describe('to a reader it has not told of its tricks', () => {
  test.use({ nimboMemory: { tricks: null } });

  test('Nimbo says where it keeps them at the third, once, and its line opens the list', async ({
    page,
  }) => {
    const { nimbo, x, y } = await arrive(page);
    const prompt = page.getByRole('textbox', { name: 'What shall we build?' });
    await prompt.focus();
    const line = page.locator('.ui-nimbo-line');
    await poke(page, x, y);
    await expect(nimbo).toHaveAttribute('data-mood', 'calm');
    // Again if a slow machine let the hand rest between two turns.
    await expect(async () => {
      for (const side of [-12, 12, -12, 12, -12, 12]) await page.mouse.move(x + side, y);
      expect(await found(page)).toContain('stroke');
    }).toPass({ intervals: [700] });
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(x - 80, y - 40, { steps: 5 });
    await expect(nimbo).toHaveAttribute('data-mood', 'held');
    await page.waitForTimeout(150);
    await page.mouse.up();
    await expect.poll(() => found(page)).toContain('pickup');

    await expect(line).toHaveText('Ooh, you found another! I keep them all in Settings.');
    // The caret stays where the reader writes.
    await expect(prompt).toBeFocused();
    await line.click();
    await expect(page).toHaveURL(/\/settings\/my-settings#settings-nimbo$/);
    await expect(page.getByText(/^3 of \d+ found$/)).toBeInViewport();

    // Said once for the account: a fourth trick brings no second line.
    const again = await arrive(page);
    await page.mouse.dblclick(again.x, again.y);
    await expect.poll(() => found(page)).toContain('spin');
    await page.waitForTimeout(2_500);
    await expect(line).toHaveCount(0);
  });
});
