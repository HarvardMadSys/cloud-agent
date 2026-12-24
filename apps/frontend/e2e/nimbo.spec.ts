import { type Page } from '@playwright/test';
import { state } from './fixture';
import { playbackRate, settled } from './motion';
import { expect, test } from './network-change';

test.afterEach(async ({ request }) => {
  const seen = await state(request);
  expect(seen.unknown).toEqual([]);
  expect(seen.creates).toEqual([]);
});

async function arrive(page: Page) {
  await page.goto('/');
  // The controls come with the choices, and Nimbo's place depends on them.
  await expect(page.getByRole('button', { name: 'Agent, model and reasoning' })).toBeVisible();
  const nimbo = page.getByRole('button', { name: 'Play with Nimbo' });
  await expect(nimbo).toBeVisible();
  await settled(page.locator('body'));
  const box = (await nimbo.boundingBox())!;
  return { nimbo, box, x: box.x + box.width / 2, y: box.y + box.height / 2 };
}

test('Nimbo does not leave the pointer as it hops, so fast pokes bring the rain', async ({
  page,
}) => {
  const { nimbo, x, y } = await arrive(page);
  const prompt = page.getByRole('textbox', { name: 'What shall we build?' });
  await prompt.focus();
  await page.mouse.click(x, y);
  // The caret stays where the reader writes.
  await expect(prompt).toBeFocused();
  await expect(nimbo).toHaveAttribute('data-mood', 'happy');
  for (let poke = 0; poke < 5; poke += 1) await page.mouse.click(x, y);
  await expect(nimbo).toHaveAttribute('data-mood', 'stormy');
  await expect(nimbo).toHaveAttribute('data-mood', 'rainbow');
  await expect(nimbo).toHaveAttribute('data-mood', 'calm');
});

test('Nimbo can be picked up, and drifts back to its seat', async ({ page }) => {
  const { nimbo, box, x, y } = await arrive(page);
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x - 120, y - 60, { steps: 5 });
  await expect(nimbo).toHaveAttribute('data-mood', 'held');
  expect((await nimbo.boundingBox())!.x).toBeCloseTo(box.x - 120, 0);
  await page.mouse.up();
  await settled(nimbo);
  const back = (await nimbo.boundingBox())!;
  expect(back.x).toBeCloseTo(box.x, 0);
  expect(back.y).toBeCloseTo(box.y, 0);
});

test('Nimbo can be caught on its way back, and stays in the hand', async ({ page }) => {
  const { nimbo, box, x, y } = await arrive(page);
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x - 160, y - 60, { steps: 5 });
  await playbackRate(page, 0.01);
  await page.mouse.up();
  await page.mouse.down();
  await expect(nimbo).toHaveAttribute('data-mood', 'held');
  const caught = (await nimbo.boundingBox())!;
  expect(caught.x).toBeLessThan(box.x - 100);
  await page.mouse.move(x - 200, y - 60, { steps: 4 });
  expect((await nimbo.boundingBox())!.x).toBeCloseTo(caught.x - 40, 0);
  await page.mouse.up();
  await playbackRate(page, 1);
  await settled(nimbo);
  expect((await nimbo.boundingBox())!.x).toBeCloseTo(box.x, 0);
});

test('Nimbo is glad of a stroke, and held inside the pane', async ({ page }) => {
  const { nimbo, x, y } = await arrive(page);
  for (const side of [-12, 12, -12, 12, -12, 12]) await page.mouse.move(x + side, y);
  await expect(nimbo).toHaveAttribute('data-mood', 'happy');
  await page.mouse.down();
  await page.mouse.move(5_000, 5_000, { steps: 4 });
  await expect(nimbo).toHaveAttribute('data-mood', 'held');
  const scrolls = await page
    .getByRole('main')
    .evaluate(
      (main) => main.scrollWidth > main.clientWidth || main.scrollHeight > main.clientHeight,
    );
  expect(scrolls).toBe(false);
  await page.mouse.up();
});

test('Tab goes from the prompt to the task’s controls, not to Nimbo', async ({ page }) => {
  const { nimbo } = await arrive(page);
  const prompt = page.getByRole('textbox', { name: 'What shall we build?' });
  await prompt.focus();
  await page.keyboard.press('Tab');
  await expect(prompt).not.toBeFocused();
  await expect(nimbo).not.toBeFocused();
  await prompt.focus();
  await page.keyboard.press('Shift+Tab');
  await expect(nimbo).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(nimbo).toHaveAttribute('data-mood', 'happy');
});

test('with reduced motion Nimbo answers with its face alone', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const { nimbo, x, y } = await arrive(page);
  await page.mouse.click(x, y);
  await expect(nimbo).toHaveAttribute('data-mood', 'happy');
  expect(await nimbo.evaluate((element) => element.getAnimations({ subtree: true }).length)).toBe(
    0,
  );
});

test('Nimbo clears the heading on the narrowest phone', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  const { box } = await arrive(page);
  const words = await page
    .getByRole('heading', { name: 'What shall we build?' })
    .evaluate((heading) => {
      const range = document.createRange();
      range.selectNodeContents(heading);
      return [...range.getClientRects()].map(({ right, bottom }) => ({ right, bottom }));
    });
  for (const { right, bottom } of words) {
    // The curl alone may reach the empty line space under the letters.
    expect(right <= box.x || bottom - 8 <= box.y).toBe(true);
  }
});
