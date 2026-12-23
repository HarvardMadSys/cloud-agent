import { expect, type Locator, type Page } from '@playwright/test';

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
    const moving = () =>
      element
        .getAnimations({ subtree: true })
        .filter(
          ({ playState, effect }) =>
            playState !== 'finished' && effect?.getComputedTiming().iterations !== Infinity,
        );
    // A change is laid out a frame before what it displaces starts to slide, while the pressed
    // button moves already: at rest is two looks in a row, a frame apart, that find nothing on its
    // way. A new observer is told of its element once a frame is drawn, also where a test has
    // stopped the page's clock or its animations: `requestAnimationFrame` and an animation's end
    // would never come.
    const frame = () =>
      new Promise<void>((drawn) => {
        const observer = new IntersectionObserver(() => {
          observer.disconnect();
          drawn();
        });
        observer.observe(document.documentElement);
      });
    for (let still = 0; still < 2; still += 1) {
      const running = moving();
      if (running.length > 0) still = -1;
      await Promise.all(running.map((animation) => animation.finished.catch(() => undefined)));
      await frame();
    }
  });
}

/**
 * Plays the page's animations at `rate` times their speed. A busy machine draws only a few frames
 * of a short movement, so a test that reads the way between two places slows it down. Wait for
 * `settled` first: Chromium can put the start of an animation under way far into the future, and
 * then it never ends.
 */
export async function playbackRate(page: Page, rate: number): Promise<void> {
  const session = await page.context().newCDPSession(page);
  await session.send('Animation.enable');
  await session.send('Animation.setPlaybackRate', { playbackRate: rate });
}

/**
 * Makes `change` with the animations all but stopped, and expects each of `parts` to set off from
 * where it was drawn and to end somewhere else. `during` looks at the page on the way.
 */
export async function expectSlides(
  page: Page,
  parts: Locator[],
  change: () => Promise<void>,
  during: () => Promise<void> = async () => {},
) {
  const tops = () =>
    Promise.all(
      parts.map((part) => part.evaluate((element) => element.getBoundingClientRect().top)),
    );
  await settled(page.locator('body'));
  const before = await tops();
  await playbackRate(page, 0.01);
  await change();
  // The slides start with the first frame that is laid out with the change.
  await page.evaluate(
    () => new Promise((drawn) => requestAnimationFrame(() => requestAnimationFrame(drawn))),
  );
  const leaving = await tops();
  await during();
  await playbackRate(page, 1);
  await settled(page.locator('body'));
  const after = await tops();
  parts.forEach((_, index) => {
    const way = after[index] - before[index];
    expect(Math.abs(way), `part ${index} moves`).toBeGreaterThan(20);
    expect((leaving[index] - before[index]) / way, `part ${index} sets off`).toBeLessThan(0.5);
  });
  await expect(page.locator('[data-exit-ghost]')).toHaveCount(0);
}

/** A click of `pressTwice`: where the row was drawn at it, and its slide's two ends. */
interface Press {
  pressedAt: number;
  startsAt: number;
  endsAt: number;
}

/**
 * Clicks `button` twice, the second time partway through the slide the first click sets `row` on,
 * and tells for each where the row was drawn at the click and where its slide starts and ends.
 * All are read by the animation's own clock: a busy machine drops frames, and a slide seen on few
 * of them looks like a jump.
 */
export async function pressTwice(button: Locator, row: Locator): Promise<[Press, Press]> {
  return button.evaluate(
    async (toggle, moving) => {
      const top = () => moving!.getBoundingClientRect().top;
      const slides = () =>
        document.getAnimations().filter(({ effect }) => {
          if (!(effect instanceof KeyframeEffect) || !effect.target?.contains(moving)) return false;
          return effect.getKeyframes().some((frame) => 'transform' in frame);
        });
      const press = async () => {
        const pressedAt = top();
        const before = new Set(slides());
        const deadline = performance.now() + 5_000;
        (toggle as HTMLElement).click();
        let begun: Animation[] = [];
        while (begun.length === 0) {
          if (performance.now() > deadline) throw new Error('The click started no slide.');
          await new Promise(requestAnimationFrame);
          begun = slides().filter((slide) => !before.has(slide));
        }
        for (const slide of begun)
          slide.currentTime = slide.effect!.getComputedTiming().endTime ?? null;
        const endsAt = top();
        for (const slide of begun) slide.currentTime = 0;
        return { pressedAt, startsAt: top(), endsAt, begun };
      };
      const { begun, ...first } = await press();
      for (const slide of begun) slide.currentTime = 90;
      const { pressedAt, startsAt, endsAt } = await press();
      return [first, { pressedAt, startsAt, endsAt }];
    },
    await row.elementHandle(),
  );
}

/**
 * Clicks `link` in the sidebar and tells where the current row's bar was drawn at the click, and
 * where its slide starts and ends, by the slide's own clock. `scrolls` is how much further the
 * menu the bar is in can scroll at the start of the slide than at its end.
 */
export async function barSlide(
  link: Locator,
): Promise<{ pressedAt: number; startsAt: number; endsAt: number; scrolls: number }> {
  return link.evaluate(async (element) => {
    const bar = () => document.querySelector<HTMLElement>('#agents-sidebar [data-active-row-bar]');
    const top = () => bar()!.getBoundingClientRect().top;
    const height = () => bar()!.closest('nav')?.scrollHeight ?? 0;
    const pressedAt = top();
    const deadline = performance.now() + 5_000;
    (element as HTMLElement).click();
    let slide: Animation | undefined;
    while (!slide) {
      if (performance.now() > deadline) throw new Error('The click started no slide.');
      await new Promise(requestAnimationFrame);
      slide = element.contains(bar()) ? bar()!.getAnimations()[0] : undefined;
    }
    slide.pause();
    slide.currentTime = 0;
    const [startsAt, atStart] = [top(), height()];
    slide.finish();
    return { pressedAt, startsAt, endsAt: top(), scrolls: atStart - height() };
  });
}
