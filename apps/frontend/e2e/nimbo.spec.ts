import { type Locator, type Page } from '@playwright/test';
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

/** The hand stops before it opens: let go while it still moves fast, Nimbo would fly. */
const rest = (page: Page) => page.waitForTimeout(150);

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
  await rest(page);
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
  await rest(page);
  await page.mouse.up();
  await page.mouse.down();
  await expect(nimbo).toHaveAttribute('data-mood', 'held');
  const caught = (await nimbo.boundingBox())!;
  expect(caught.x).toBeLessThan(box.x - 100);
  await page.mouse.move(x - 200, y - 60, { steps: 4 });
  expect((await nimbo.boundingBox())!.x).toBeCloseTo(caught.x - 40, 0);
  await rest(page);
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
  await rest(page);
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

/** The rest of its play comes after the page: a poke is answered with a trick once it is here. */
async function playLoaded(page: Page, nimbo: Locator, x: number, y: number) {
  await page.mouse.click(x, y);
  await expect
    .poll(() => nimbo.evaluate((element) => element.getAnimations({ subtree: true }).length))
    .toBeGreaterThan(0);
  await expect(nimbo).toHaveAttribute('data-mood', 'calm');
  await settled(nimbo);
}

/**
 * Throws it up and to the left. The page's clock is stepped by hand from here on: its speed is
 * read from the clock and its flight is drawn by it, and a busy machine would let it rest in the
 * hand or skip most of the way.
 */
async function throwIt(page: Page, x: number, y: number) {
  await page.clock.pauseAt(Date.now() + 5_000);
  await page.mouse.move(x, y);
  await page.mouse.down();
  for (let step = 1; step <= 8; step += 1) {
    await page.mouse.move(x - step * 30, y - step * 6);
    await page.clock.runFor(16);
  }
  await page.mouse.up();
}

test('Nimbo flies when it is thrown, bounces inside the pane and comes back', async ({ page }) => {
  await page.clock.install();
  const { nimbo, box, x, y } = await arrive(page);
  await playLoaded(page, nimbo, x, y);
  await throwIt(page, x, y);
  await expect(nimbo).toHaveAttribute('data-mood', 'amazed');
  // Every third frame of the flight, as it is drawn.
  const look = () =>
    nimbo.evaluate((element) => {
      let pane: Element | null = element.parentElement;
      while (pane && !/auto|scroll/.test(getComputedStyle(pane).overflowY))
        pane = pane.parentElement;
      const [room, now] = [pane!.getBoundingClientRect(), element.getBoundingClientRect()];
      return {
        flying: element.hasAttribute('data-flying'),
        left: now.left - room.left,
        outside:
          now.left < room.left ||
          now.right > room.right ||
          now.top < room.top ||
          now.bottom > room.bottom,
        scrolls: pane!.scrollWidth > pane!.clientWidth || pane!.scrollHeight > pane!.clientHeight,
      };
    });
  const seen = [await look()];
  while (seen[seen.length - 1].flying && seen.length < 60) {
    await page.clock.runFor(50);
    seen.push(await look());
  }
  const flight = seen.filter(({ flying }) => flying);
  // At most 1.6 seconds, and long enough to be a flight.
  expect(seen.length).toBeLessThanOrEqual(34);
  expect(flight.length).toBeGreaterThan(8);
  expect(flight.filter(({ outside }) => outside)).toEqual([]);
  expect(flight.filter(({ scrolls }) => scrolls)).toEqual([]);
  // It reached the pane's edge and turned there.
  const lefts = flight.map(({ left }) => left);
  const turned = lefts.indexOf(Math.min(...lefts));
  expect(lefts[turned]).toBeLessThan(40);
  expect(lefts[lefts.length - 1]).toBeGreaterThan(lefts[turned] + 20);
  await page.clock.resume();
  await expect(nimbo).toHaveAttribute('data-mood', 'happy');
  await settled(nimbo);
  const back = (await nimbo.boundingBox())!;
  expect(back.x).toBeCloseTo(box.x, 0);
  expect(back.y).toBeCloseTo(box.y, 0);
});

test('Nimbo can be caught in flight, and stays in the hand', async ({ page }) => {
  await page.clock.install();
  const { nimbo, box, x, y } = await arrive(page);
  await playLoaded(page, nimbo, x, y);
  await throwIt(page, x, y);
  await expect(nimbo).toHaveAttribute('data-mood', 'amazed');
  await page.clock.runFor(150);
  const flying = (await nimbo.boundingBox())!;
  expect(flying.x).toBeLessThan(box.x - 400);
  await page.mouse.move(flying.x + flying.width / 2, flying.y + flying.height / 2);
  await page.mouse.down();
  await expect(nimbo).toHaveAttribute('data-mood', 'held');
  await expect(nimbo).not.toHaveAttribute('data-flying');
  const caught = (await nimbo.boundingBox())!;
  expect(caught.x).toBeCloseTo(flying.x, 0);
  expect(caught.y).toBeCloseTo(flying.y, 0);
  // The flight is over: it does not go on under the hand.
  await page.clock.runFor(300);
  expect((await nimbo.boundingBox())!.x).toBeCloseTo(caught.x, 0);
  await page.mouse.move(flying.x + flying.width / 2 + 40, flying.y + flying.height / 2, {
    steps: 4,
  });
  expect((await nimbo.boundingBox())!.x).toBeCloseTo(caught.x + 40, 0);
  // The hand rests before it opens, so this is no second throw.
  await page.clock.runFor(200);
  await page.mouse.up();
  await expect(nimbo).toHaveAttribute('data-mood', 'happy');
  await page.clock.resume();
  await settled(nimbo);
  expect((await nimbo.boundingBox())!.x).toBeCloseTo(box.x, 0);
});

test('Nimbo is dizzy after a shake, and a poke does nothing until it has passed', async ({
  page,
}) => {
  const { nimbo, x, y } = await arrive(page);
  await playLoaded(page, nimbo, x, y);
  await page.mouse.move(x, y);
  await page.mouse.down();
  for (let turn = 0; turn < 9; turn += 1) await page.mouse.move(x - (turn % 2 ? 20 : 110), y - 40);
  await expect(nimbo).toHaveAttribute('data-mood', 'dizzy');
  await page.mouse.up();
  await settled(nimbo);
  await page.mouse.click(x, y);
  await expect(nimbo).toHaveAttribute('data-mood', 'dizzy');
  await expect(nimbo).toHaveAttribute('data-mood', 'calm');
  await page.mouse.click(x, y);
  await expect(nimbo).toHaveAttribute('data-mood', 'happy');
});

test('Nimbo spins at a double-click, and giggles under a finger that stays', async ({ page }) => {
  const { nimbo, x, y } = await arrive(page);
  await playLoaded(page, nimbo, x, y);
  await playbackRate(page, 0.01);
  await page.mouse.dblclick(x, y);
  const spins = () =>
    nimbo.evaluate((element) =>
      element
        .getAnimations({ subtree: true })
        .some((movement) =>
          (movement.effect as KeyframeEffect)
            .getKeyframes()
            .some(({ transform }) => String(transform).includes('rotate(360deg)')),
        ),
    );
  await expect.poll(spins).toBe(true);
  // The button itself stays under the pointer.
  expect(await nimbo.evaluate((element) => element.getAnimations().length)).toBe(0);
  await playbackRate(page, 1);
  await expect(nimbo).toHaveAttribute('data-mood', 'calm');
  await page.mouse.down();
  await expect(nimbo).toHaveAttribute('data-tickled', '');
  await expect(nimbo).toHaveAttribute('data-mood', 'happy');
  await page.mouse.up();
  await expect(nimbo).not.toHaveAttribute('data-tickled');
  // The release was no poke: it is calm again, and has not counted towards its rain.
  await expect(nimbo).toHaveAttribute('data-mood', 'calm');
});
