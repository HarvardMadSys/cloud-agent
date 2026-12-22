import { type Locator, type Page } from '@playwright/test';

/**
 * Waits until nothing in `locator` is still arriving. A sheet slides in, a
 * menu grows from its trigger and a pressed button springs back, so a box
 * read straight after a click is of something on its way. Looping
 * indicators (a pulse, a spinner) never finish and are not waited for.
 *
 * A closed menu or dialog also stays on screen for the length of an exit as a
 * copy that takes no input (`lib/exitGhost.tsx`). A copy has no role or name,
 * so find what you assert on by role, or inside the part of the page it is
 * in, not by its text alone.
 */
export async function settled(locator: Locator): Promise<void> {
  await locator.evaluate(async (element) => {
    const running = element
      .getAnimations({ subtree: true })
      .filter((animation) => animation.effect?.getComputedTiming().iterations !== Infinity);
    await Promise.all(running.map((animation) => animation.finished.catch(() => undefined)));
  });
}

/**
 * Plays the page's animations at `rate` times their speed. A busy machine draws only a few frames
 * of a short movement, so a test that reads the way between two places slows it down.
 */
export async function playbackRate(page: Page, rate: number): Promise<void> {
  const session = await page.context().newCDPSession(page);
  await session.send('Animation.enable');
  await session.send('Animation.setPlaybackRate', { playbackRate: rate });
}
