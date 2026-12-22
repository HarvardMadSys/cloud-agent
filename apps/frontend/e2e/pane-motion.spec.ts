import { type Page } from '@playwright/test';
import { settled } from './motion';
import { expect, test } from './network-change';

// The panes beside the conversation and the composer change the layout once and
// slide to it from what was drawn (`PaneMotion`, `ComposerMorph`). Only a
// browser draws that. Movements started while `hold` is set stand still that
// many milliseconds in, so what is drawn midway is read without a clock.

interface Started {
  on: string;
  moves: boolean;
  duration: unknown;
}

declare global {
  interface Window {
    hold: number | null;
    held: Animation[];
    started: Started[];
    shifts: number;
  }
}

async function watchMotion(page: Page) {
  await page.addInitScript(() => {
    window.hold = null;
    window.held = [];
    window.started = [];
    window.shifts = 0;
    const animate = Element.prototype.animate;
    Element.prototype.animate = function (this: Element, keyframes, options) {
      const animation = animate.call(this, keyframes, options);
      const first = Array.isArray(keyframes) ? keyframes[0] : undefined;
      window.started.push({
        on: this.id || this.getAttribute('data-side-pane') || this.className.toString(),
        moves:
          first?.translate !== undefined ||
          (typeof first?.transform === 'string' && !/\(0(px)?(, 0(px)?)?\)/.test(first.transform)),
        duration: typeof options === 'object' ? options.duration : options,
      });
      if (window.hold !== null) {
        animation.pause();
        animation.currentTime = window.hold;
        window.held.push(animation);
      }
      return animation;
    };
    // Shifts straight after a press count here: the page's own motion is meant
    // to hide them, and a shift compensated by a transform is none.
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries())
        window.shifts += (entry as PerformanceEntry & { value: number }).value;
    }).observe({ type: 'layout-shift' });
  });
}

const hold = (page: Page, ms: number) => page.evaluate((at) => void (window.hold = at), ms);

/** Lets what stands still run on, and what starts from now on run as usual. */
async function release(page: Page) {
  await page.evaluate(() => {
    window.hold = null;
    for (const animation of window.held.splice(0)) {
      if (animation.playState === 'paused') animation.play();
    }
  });
}

/** Where the conversation, the composer and the workspace are drawn, once laid out. */
function drawn(page: Page) {
  return page.evaluate(async () => {
    await new Promise(requestAnimationFrame);
    await new Promise(requestAnimationFrame);
    const at = (selector: string) => {
      const element = document.querySelector<HTMLElement>(selector);
      if (!element?.getClientRects().length) return null;
      const { left, top, right, bottom } = element.getBoundingClientRect();
      const opacity = Number(getComputedStyle(element).opacity);
      return { left, top, right, bottom, opacity };
    };
    return {
      column: at('[data-conversation] > *')!,
      composer: at('[data-composer-dock]')!,
      pane: at('#job-workspace-pane'),
      controls: at('.ui-composer-controls'),
      edge: at('[data-composer-shell]:last-of-type > *') ?? at('.ui-composer')!,
      frame: at('.ui-composer')!,
    };
  });
}

const toggle = (page: Page) => page.locator('button[aria-controls="job-workspace-pane"]');
const workspace = (page: Page) => page.locator('#job-workspace-pane');
const view = (page: Page, name: string) =>
  page.getByRole('navigation', { name: 'Run views' }).getByRole('button', { name });

async function open(page: Page) {
  await watchMotion(page);
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  // The first opening also loads the panel's code.
  await toggle(page).click();
  await expect(workspace(page)).toBeVisible();
  await settled(page.locator('body'));
  await page.keyboard.press('Escape');
  await expect(workspace(page)).toBeHidden();
  await settled(page.locator('body'));
  // No tooltip over what is measured.
  await page.mouse.move(700, 300);
  await page.evaluate(() => {
    window.started = [];
    window.shifts = 0;
  });
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});

test.describe('beside the conversation', () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test('the workspace slides in and out, and the conversation slides aside and back', async ({
    page,
  }) => {
    await open(page);
    const closed = await drawn(page);

    await hold(page, 0);
    await toggle(page).click();
    // The first frame: the conversation where it was, the pane not yet seen.
    const start = await drawn(page);
    expect(start.column.left).toBeCloseTo(closed.column.left, 0);
    expect(start.composer.left).toBeCloseTo(closed.composer.left, 0);
    expect(start.pane).toMatchObject({ opacity: 0 });
    await release(page);
    await settled(page.locator('body'));
    const opened = await drawn(page);
    expect(opened.column.left).toBeLessThan(closed.column.left - 50);
    expect(opened.pane!.right).toBe(1440);
    expect(start.pane!.left - opened.pane!.left).toBeCloseTo(24, 0);
    await expect(page.locator('[data-conversation] > *')).toHaveCSS('translate', 'none');
    await expect(workspace(page)).toHaveCSS('transform', 'none');

    await hold(page, 60);
    await workspace(page).getByRole('button', { name: 'Close sidebar' }).click();
    // Closed for the page at once, and still drawn where it was.
    await expect(workspace(page)).toHaveAttribute('hidden');
    await expect(workspace(page)).toHaveAttribute('inert');
    await expect(toggle(page)).toHaveAttribute('aria-expanded', 'false');
    await expect(toggle(page)).toBeFocused();
    const leaving = await drawn(page);
    expect(leaving.pane!.left).toBeGreaterThan(opened.pane!.left);
    expect(leaving.pane!.left).toBeLessThan(opened.pane!.left + 24);
    expect(leaving.pane!.right - leaving.pane!.left).toBeCloseTo(560, 0);
    expect(leaving.pane!.opacity).toBeGreaterThan(0);
    expect(leaving.column.left).toBeGreaterThan(opened.column.left);
    expect(leaving.column.left).toBeLessThan(closed.column.left);
    await release(page);
    await expect(workspace(page)).toBeHidden();
    await expect(workspace(page)).not.toHaveAttribute('inert');
    await expect(workspace(page)).not.toHaveAttribute('data-exit-ghost');
    await settled(page.locator('body'));
    expect(await drawn(page)).toEqual(closed);
    expect(await page.evaluate(() => window.shifts)).toBeLessThan(0.02);
  });

  test('in a long transcript only what is in view is moved, and all of it is', async ({
    page,
    request,
  }) => {
    const source = Array.from({ length: 200 }, (_, index) => ({
      id: index + 1,
      seq: index + 1,
      attempt_id: 1,
      job_id: 'source',
      turn_no: 1,
      created_at: '2026-10-17T00:00:05Z',
      event_type: 'message',
      payload: {
        text: `Part ${index}. ${'A line of the reply. '.repeat(24)}`,
        usage_id: `m${index}`,
      },
    }));
    await request.post('/__fixture/config', { data: { threadEvents: { source } } });
    await page.addInitScript(() =>
      localStorage.setItem('agents.transcript.presentation.default:browser-owner', 'detailed'),
    );
    await open(page);
    /** Where each paragraph on screen is drawn, and the tallest thing being moved. */
    const read = () =>
      page.evaluate(async () => {
        await new Promise(requestAnimationFrame);
        await new Promise(requestAnimationFrame);
        const scroller = document.querySelector('[data-conversation]')!;
        const view = scroller.getBoundingClientRect();
        const lefts = [...scroller.querySelectorAll('p')]
          .map((paragraph) => paragraph.getBoundingClientRect())
          .filter((box) => box.height > 0 && box.bottom > view.top && box.top < view.bottom)
          .map((box) => Math.round(box.left));
        const moved = window.held
          .map((animation) => (animation.effect as KeyframeEffect).target!)
          .filter((target) => scroller.contains(target))
          .map((target) => target.getBoundingClientRect().height);
        return {
          lefts: [...new Set(lefts)],
          tallest: Math.max(0, ...moved),
          all: scroller.scrollHeight,
        };
      });
    const closed = await read();
    expect(closed.all).toBeGreaterThan(9000);
    expect(closed.lefts).toHaveLength(1);

    await hold(page, 0);
    await toggle(page).click();
    const start = await read();
    expect(start.lefts).toEqual(closed.lefts);
    expect(start.tallest).toBeGreaterThan(0);
    expect(start.tallest).toBeLessThan(1800);
    await release(page);
    await settled(page.locator('body'));
    const [left] = (await read()).lefts;
    expect(left).toBeLessThan(closed.lefts[0]);
  });

  test('toggled midway, everything turns round from where it is drawn', async ({ page }) => {
    await open(page);
    const closed = await drawn(page);
    /** Toggles as a press does, and reads the page on both sides of it. */
    const press = async (ms: number) => {
      const before = await drawn(page);
      // The next movements start here and stand at their first frame.
      await hold(page, 0);
      await page.evaluate(() =>
        document.querySelector<HTMLElement>('button[aria-controls="job-workspace-pane"]')!.click(),
      );
      await page.waitForTimeout(0);
      const after = await drawn(page);
      await page.evaluate((at) => {
        for (const animation of window.held) {
          // One that was cancelled would start again if given a time.
          if (animation.playState === 'paused') animation.currentTime = at;
        }
      }, ms);
      return { before, after };
    };
    await press(70);
    for (const ms of [50, 40, 70]) {
      const { before, after } = await press(ms);
      expect(after.column.left).toBeCloseTo(before.column.left, 0);
      expect(after.pane!.left).toBeCloseTo(before.pane!.left, 0);
      expect(after.pane!.opacity).toBeCloseTo(before.pane!.opacity, 2);
    }
    await release(page);
    await expect(workspace(page)).toBeHidden();
    await settled(page.locator('body'));
    expect(await drawn(page)).toEqual(closed);
  });

  test('full screen fades in at its size and leaves the conversation where it is', async ({
    page,
  }) => {
    await open(page);
    await toggle(page).click();
    await settled(page.locator('body'));
    const beside = await drawn(page);
    await page.evaluate(() => (window.shifts = 0));

    await hold(page, 0);
    await page.getByRole('button', { name: 'Full screen' }).click();
    const full = await drawn(page);
    expect(full.pane).toMatchObject({ left: 0, top: 0, right: 1440, bottom: 900, opacity: 0 });
    expect(full.column).toEqual(beside.column);
    await release(page);
    await settled(page.locator('body'));

    await page.getByRole('button', { name: 'Exit full screen' }).click();
    await settled(page.locator('body'));
    expect(await drawn(page)).toEqual(beside);
    expect(await page.evaluate(() => window.shifts)).toBeLessThan(0.02);
  });

  test('a menu opened from the composer while it slides opens at its button', async ({ page }) => {
    await open(page);
    await hold(page, 40);
    await toggle(page).click();
    const button = page.locator('.ui-composer-controls button[aria-haspopup]').first();
    await button.click();
    await release(page);
    const menu = page.getByRole('menu');
    await expect(menu).toBeVisible();
    await settled(page.locator('body'));
    const from = (await button.boundingBox())!;
    const panel = (await menu.boundingBox())!;
    expect(Math.abs(panel.x - from.x)).toBeLessThan(2);
  });

  test('the step details leave with what they held', async ({ page }) => {
    await open(page);
    await view(page, 'trajectory').click();
    await page.locator('[data-step-key]').first().click();
    const pane = page.locator('#job-inspector-pane');
    const close = page.getByRole('button', { name: 'Close details' });
    await expect(close).toBeVisible();
    await settled(page.locator('body'));

    // The rule under the tabs goes to the tab pressed.
    const rule = pane.getByRole('tablist').locator('[data-placed]');
    await pane.getByRole('tab').last().click();
    await settled(pane);
    const tab = (await pane.getByRole('tab').last().boundingBox())!;
    const under = (await rule.boundingBox())!;
    expect(under.x).toBeCloseTo(tab.x, 0);
    expect(under.width).toBeCloseTo(tab.width, 0);

    await hold(page, 40);
    await close.click();
    await expect(pane).toHaveAttribute('hidden');
    await expect(close).toHaveCount(0); // Not in the accessibility tree.
    expect(await pane.evaluate((element) => element.textContent!.length)).toBeGreaterThan(20);
    expect((await pane.boundingBox())!.width).toBeCloseTo(400, 0);
    await release(page);
    await expect(pane).toBeHidden();
    await expect(pane).toBeEmpty();
  });

  test('the composer keeps its bottom edge as its controls come and go', async ({ page }) => {
    await open(page);
    const chat = await drawn(page);
    const height = (at: typeof chat) => at.edge.bottom - at.edge.top;

    await hold(page, 50);
    await view(page, 'trajectory').click();
    const midway = await drawn(page);
    expect(midway.frame.bottom).toBeCloseTo(chat.frame.bottom, 0);
    expect(midway.edge.top).toBeGreaterThan(chat.edge.top);
    expect(midway.edge.top).toBeLessThan(midway.frame.top);
    expect(midway.controls!.top).toBeCloseTo(chat.controls!.top, 0);
    expect(midway.controls!.opacity).toBeLessThan(1);

    // Back before it has settled: the edge and the controls go on from there.
    await hold(page, 0);
    await view(page, 'chat').click();
    const back = await drawn(page);
    expect(back.edge.top).toBeCloseTo(midway.edge.top, 0);
    expect(back.controls!.opacity).toBeCloseTo(midway.controls!.opacity, 2);
    await release(page);
    await settled(page.locator('body'));
    expect(await drawn(page)).toEqual(chat);
    await expect(page.locator('[data-composer-shell]')).toHaveCount(0);

    await view(page, 'trajectory').click();
    await settled(page.locator('body'));
    const resting = await drawn(page);
    expect(resting.controls).toBeNull();
    expect(resting.frame.bottom).toBeCloseTo(chat.frame.bottom, 0);
    expect(height(resting)).toBeLessThan(height(chat) - 30);
  });

  test('with reduced motion nothing moves, and the pane fades', async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await open(page);
    await toggle(page).click();
    await expect(workspace(page)).toBeVisible();
    await settled(page.locator('body'));
    await view(page, 'trajectory').click();
    await view(page, 'chat').click();
    await toggle(page).click();
    await expect(workspace(page)).toBeHidden();
    const started = await page.evaluate(() => window.started);
    expect(started.filter(({ moves }) => moves)).toEqual([]);
    const fades = started.filter(({ on }) => on === 'job-workspace-pane');
    expect(fades.map(({ duration }) => duration)).toEqual([160, 160]);
  });
});

test.describe('at 884 px', () => {
  test.use({ viewport: { width: 884, height: 685 } });

  test('the sheet slides out over the page, which is in reach at once', async ({ page }) => {
    await open(page);
    await toggle(page).click();
    await settled(page.locator('body'));
    await hold(page, 60);
    await page.keyboard.press('Escape');
    await expect(workspace(page)).toHaveAttribute('hidden');
    const leaving = await drawn(page);
    expect(leaving.pane!.left).toBeGreaterThan(884 - 560);
    expect(leaving.pane!.right - leaving.pane!.left).toBeCloseTo(560, 0);
    await expect(toggle(page)).toBeFocused();
    expect(await toggle(page).evaluate((button) => button.closest('[inert]'))).toBeNull();
    await release(page);
    await expect(workspace(page)).toBeHidden();
  });
});
