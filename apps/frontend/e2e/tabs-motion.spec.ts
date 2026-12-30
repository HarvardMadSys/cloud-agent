import { type Locator, type Page } from '@playwright/test';
import { heldAdministrator, readsOf } from './adminPages';
import { settled } from './motion';
import { expect, test } from './network-change';

// The shared tabs and lists of sections: what marks the current item slides to the one chosen.

async function openAdmin(page: Page, path: '/setup' | '/admin/activity') {
  const { answer } = await heldAdministrator(page, 'few');
  for (const read of [...readsOf('/admin/settings/general'), ...readsOf('/admin/sandboxes')])
    await answer(read);
  await page.goto(path);
  if (path !== '/setup') return;
  await page.getByLabel('Administrator recovery token', { exact: true }).fill('fixture');
  await page.getByRole('button', { name: 'Unlock setup' }).click();
}

/** Chooses `item` and tells, by the slide's own clock, where its ground starts and ends. */
function groundSlide(item: Locator) {
  return item.evaluate(async (chosen) => {
    const bar = chosen.closest<HTMLElement>('.group\\/pills')!;
    const parts = [...bar.querySelectorAll('[aria-hidden="true"] > span > span')];
    const drawn = () => {
      const [, start, end] = parts.map((part) => part.getBoundingClientRect());
      return { left: start.left, top: start.top, right: end.right, bottom: end.bottom };
    };
    const box = (element: Element) => {
      const { left, top, right, bottom } = element.getBoundingClientRect();
      return { left, top, right, bottom };
    };
    const from = box(bar.querySelector('[aria-selected="true"], [aria-pressed="true"]')!);
    (chosen as HTMLElement).click();
    const deadline = performance.now() + 5_000;
    while (!parts[0].getAnimations().length) {
      if (performance.now() > deadline) throw new Error('The click started no slide.');
      await new Promise(requestAnimationFrame);
    }
    const slides = parts.flatMap((part) => part.getAnimations());
    for (const slide of slides) slide.pause();
    for (const slide of slides) slide.currentTime = 0;
    const startsAt = drawn();
    for (const slide of slides) slide.currentTime = slide.effect!.getComputedTiming().endTime!;
    const endsAt = drawn();
    for (const slide of slides) slide.finish();
    return { from, startsAt, endsAt, to: box(chosen) };
  });
}

for (const width of [1280, 390]) {
  test(`the current settings section’s ground slides to the one chosen at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await openAdmin(page, '/setup');
    const list = page.getByRole('navigation', { name: 'Subjects of the settings' });
    const tab = (name: string) => list.getByRole('button', { name, exact: true });
    await expect(tab('General')).toHaveAttribute('aria-pressed', 'true');
    // The last one is in another row where the list wraps, and further down where it does not.
    for (const name of ['Alerts and logs', 'Sign-in']) {
      await settled(list);
      const { from, startsAt, endsAt, to } = await groundSlide(tab(name));
      for (const side of ['left', 'top', 'right'] as const) {
        expect(Math.abs(startsAt[side] - from[side]), `${name} from ${side}`).toBeLessThan(1);
        expect(Math.abs(endsAt[side] - to[side]), `${name} to ${side}`).toBeLessThan(1);
      }
      expect(Math.abs(to.top - from.top)).toBeGreaterThan(20);
      await expect(tab(name)).toHaveAttribute('aria-pressed', 'true');
      await expect(list.locator('[data-travelling]')).toHaveCount(0);
    }
  });
}

test('the rule under a page’s views slides to the one chosen, and a narrow strip shows it whole', async ({
  page,
}) => {
  await openAdmin(page, '/admin/activity');
  const strip = page.getByRole('group', { name: 'Lists' });
  const rule = strip.locator('[data-placed]');
  const under = async (name: string) => {
    const [line, tab] = await Promise.all([
      rule.boundingBox(),
      strip.getByRole('button', { name }).boundingBox(),
    ]);
    return Math.abs(line!.x - tab!.x) + Math.abs(line!.width - tab!.width);
  };
  // Too narrow for the last one, which is cut off until it is chosen.
  await strip.evaluate((element) => (element.style.width = '4rem'));
  const turns = strip.getByRole('button', { name: 'Turns' });
  await expect(turns).not.toBeInViewport({ ratio: 1 });
  await expect(rule).not.toHaveAttribute('data-animate');
  expect(await under('Tasks')).toBeLessThan(1);
  await turns.evaluate((button) => (button as HTMLElement).click());
  await expect(rule).toHaveAttribute('data-animate');
  await settled(strip);
  expect(await under('Turns')).toBeLessThan(1);
  await expect(turns).toBeInViewport({ ratio: 1 });
});

test('with reduced motion the section’s ground is on the one chosen at once', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await openAdmin(page, '/setup');
  const list = page.getByRole('navigation', { name: 'Subjects of the settings' });
  const tab = list.getByRole('button', { name: 'Alerts and logs' });
  // Every change of the mark from the click until the tab is chosen and two frames are drawn.
  const travelled = await tab.evaluate(async (element) => {
    let marks = 0;
    const observer = new MutationObserver((changes) => (marks += changes.length));
    observer.observe(element.parentElement!, { attributeFilter: ['data-travelling'] });
    (element as HTMLElement).click();
    const frame = () => new Promise(requestAnimationFrame);
    while (element.getAttribute('aria-pressed') !== 'true') await frame();
    await frame();
    await frame();
    observer.disconnect();
    return marks;
  });
  expect(travelled).toBe(0);
});
