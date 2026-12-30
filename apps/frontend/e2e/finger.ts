import type { Locator } from '@playwright/test';

/** How much of the page's height, over the middle of `control`, a finger presses it at. */
export const fingerHeight = (control: Locator) =>
  control.evaluate((element) => {
    element.scrollIntoView({ block: 'center' });
    const { left, width, top, height } = element.getBoundingClientRect();
    const at = (y: number) => element.contains(document.elementFromPoint(left + width / 2, y));
    const middle = Math.round(top + height / 2);
    let [from, to] = [middle, middle];
    while (at(from - 1)) from -= 1;
    while (at(to)) to += 1;
    return to - from;
  });
