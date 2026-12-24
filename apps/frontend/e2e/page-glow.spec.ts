import { type Page } from '@playwright/test';
import { state } from './fixture';
import { expect, test } from './network-change';

test.afterEach(async ({ request }) => {
  const seen = await state(request);
  expect(seen.unknown).toEqual([]);
  expect(seen.creates).toEqual([]);
});

/** Where the near light is, in percent of the pane. */
function light(page: Page): Promise<number> {
  return page
    .locator('.ui-page-glow')
    .evaluate((glow) => Number.parseFloat(getComputedStyle(glow).getPropertyValue('--ui-glow-x')));
}

async function arrive(page: Page) {
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Agent, model and reasoning' })).toBeVisible();
  const pane = (await page.locator('.ui-page-glow').boundingBox())!;
  return (share: number) => page.mouse.move(pane.x + pane.width * share, pane.y + 200);
}

test('the light over New task follows the mouse, and moves nothing else', async ({ page }) => {
  const point = await arrive(page);
  expect(await light(page)).toBe(16);
  const box = page.getByRole('textbox', { name: 'What shall we build?' });
  const before = await box.boundingBox();
  await point(0.9);
  await expect.poll(() => light(page)).toBeGreaterThan(80);
  await point(0.5);
  await expect.poll(async () => Math.abs((await light(page)) - 50)).toBeLessThan(1);
  expect(await box.boundingBox()).toEqual(before);
});

test('the light goes back to rest when reduced motion is switched on', async ({ page }) => {
  const point = await arrive(page);
  await point(0.9);
  await expect.poll(() => light(page)).toBeGreaterThan(80);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await expect.poll(() => light(page)).toBe(16);
});

test('the light stays where it is with reduced motion', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const point = await arrive(page);
  await point(0.9);
  await page.evaluate(() => new Promise((drawn) => setTimeout(drawn, 300)));
  expect(await light(page)).toBe(16);
});
