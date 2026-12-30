import { type Page } from '@playwright/test';
import { hold, noUnknownCalls, outlineGone, readNothingAhead } from './fixture';
import { expect, test } from './network-change';

// These wrap Element.animate before the app loads, to count the entrances, read the new page's
// first frame, and measure the workspace while its page moves (`pageEntrance.ts`).

interface Entrance {
  path: string;
  /** The page's, or its outline's. */
  heading: string | null | undefined;
  opacity: number;
  transform: string;
  duration: unknown;
  easing: unknown;
  fill: unknown;
  taskOpening: boolean;
}

interface DialogRead {
  moving: number;
  opacity: string;
  dialog: number[];
}

declare global {
  interface Window {
    entrances: Entrance[];
    entranceAnimations: Animation[];
    overflow: number[];
    dialogReads: DialogRead[];
  }
}

async function recordEntrances(page: Page) {
  await page.addInitScript(() => {
    window.entrances = [];
    window.entranceAnimations = [];
    window.overflow = [];
    const animate = Element.prototype.animate;
    const measure = (workspace: HTMLElement, animation: Animation) => {
      const frame = () => {
        window.overflow.push(workspace.scrollHeight - workspace.clientHeight);
        if (animation.playState === 'running') requestAnimationFrame(frame);
      };
      frame();
    };
    Element.prototype.animate = function (this: Element, keyframes, options) {
      const animation = animate.call(this, keyframes, options);
      const workspace = this.parentElement;
      if (workspace?.id === 'agents-workspace') {
        const style = getComputedStyle(this);
        const timing = typeof options === 'object' ? options : { duration: options };
        window.entrances.push({
          path: window.location.pathname,
          heading: this.querySelector('h1')?.textContent,
          opacity: Number(style.opacity),
          transform: style.transform,
          duration: timing.duration,
          easing: timing.easing,
          fill: timing.fill,
          taskOpening: this.hasAttribute('data-task-opening'),
        });
        window.entranceAnimations.push(animation);
        measure(workspace, animation);
      }
      return animation;
    };
  });
}

const entrances = (page: Page) => page.evaluate(() => window.entrances);

/** Drawn, half opaque, 4px high. */
const FIRST_FRAME = {
  opacity: 0.5,
  transform: 'matrix(1, 0, 0, 1, 0, -4)',
  duration: 240,
  easing: 'cubic-bezier(0.22, 1, 0.36, 1)',
  fill: 'none',
};

const entering = (page: Page) =>
  page.evaluate(() =>
    [...document.querySelectorAll('#agents-workspace > *')].some(
      (element) => element.getAnimations().length > 0,
    ),
  );

/** Slow every animation of the page tenfold, as the browser's developer tools can. */
async function slowMotion(page: Page) {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Animation.enable');
  await cdp.send('Animation.setPlaybackRate', { playbackRate: 0.1 });
}

async function openSettings(page: Page) {
  await page.getByRole('button', { name: /^Account menu/ }).click();
  await page
    .getByRole('menu', { name: 'Account menu' })
    .getByRole('menuitem', { name: 'My settings', exact: true })
    .click();
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await recordEntrances(page);
});
test.afterEach(noUnknownCalls);

test('a page reached by a link fades in, readable from its first frame', async ({ page }) => {
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  expect(await entrances(page)).toEqual([]);

  await openSettings(page);
  await page.waitForURL('**/settings/my-settings');

  await expect.poll(async () => (await entrances(page)).length).toBeGreaterThan(0);
  for (const entrance of await entrances(page)) {
    expect(entrance).toMatchObject({ ...FIRST_FRAME, taskOpening: false });
  }
  await expect.poll(() => entering(page)).toBe(false);
  const shown = page.locator('#agents-workspace > *');
  for (const element of await shown.all()) {
    await expect(element).toHaveCSS('opacity', '1');
    await expect(element).toHaveCSS('transform', 'none');
    expect(await element.evaluate((node) => node.getAttribute('style'))).toBeNull();
  }
});

test('a page that fits the workspace keeps it unscrollable while it fades in', async ({ page }) => {
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  const fills = () =>
    page.evaluate(() => {
      const workspace = document.getElementById('agents-workspace')!;
      const { height } = workspace.firstElementChild!.getBoundingClientRect();
      return height === workspace.clientHeight && workspace.scrollHeight === height;
    });
  expect(await fills()).toBe(true);

  await page
    .locator('#agents-sidebar')
    .getByRole('link', { name: 'Other conversation', exact: true })
    .click();
  await page.waitForURL('**/other');
  await expect.poll(() => entering(page)).toBe(false);
  expect(await fills()).toBe(true);

  const overflow = await page.evaluate(() => window.overflow);
  expect(overflow.length).toBeGreaterThan(1);
  expect(Math.max(...overflow)).toBeLessThanOrEqual(0);
});

test('each settings page fades in, and the list of them stays still', async ({ page }) => {
  await page.route('**/api/v1/agent/teams', (route) => route.fulfill({ json: { teams: [] } }));
  await page.goto('/settings/my-settings');
  const tabs = page.getByRole('navigation', { name: 'Settings', exact: true });

  await tabs.getByRole('link', { name: 'Keyboard shortcuts', exact: true }).click();
  await page.waitForURL('**/settings/keyboard-shortcuts');
  await tabs.getByRole('link', { name: 'Environments', exact: true }).click();
  await page.waitForURL('**/settings/environments');
  await expect(page.getByRole('button', { name: 'New environment', exact: true })).toBeVisible();
  const seen = await entrances(page);
  // From the click, so before the address moves (`sectionOpening.ts`).
  expect(seen[0]).toMatchObject({ path: '/settings/my-settings', heading: 'Keyboard shortcuts' });
  expect(new Set(seen.map((entrance) => entrance.heading))).toEqual(
    new Set(['Keyboard shortcuts', 'Environments']),
  );
  for (const entrance of seen) expect(entrance).toMatchObject(FIRST_FRAME);
  // Only the page's own column: the list is in the sidebar, outside the workspace.
  expect(await tabs.evaluate((list) => list.closest('#agents-workspace'))).toBeNull();
  await expect.poll(() => entering(page)).toBe(false);
});

test('a task opened from the sidebar fades in at the click, once', async ({ page }) => {
  await readNothingAhead(page);
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  await outlineGone(page);
  const { release } = hold(page, (url) => url.pathname.endsWith('/jobs/other/thread'));

  await page
    .locator('#agents-sidebar')
    .getByRole('link', { name: 'Other conversation', exact: true })
    .click();

  const opening = page.locator('[data-task-opening]');
  await expect(opening).toBeVisible();
  await expect.poll(() => entering(page)).toBe(false);
  // The outline is drawn by the page being left and then by the task's own, which joins.
  const drawn = await entrances(page);
  expect(drawn.length).toBeGreaterThan(0);
  for (const entrance of drawn)
    expect(entrance).toEqual({
      ...FIRST_FRAME,
      path: '/other',
      heading: 'Other conversation',
      taskOpening: true,
    });
  const starts = await page.evaluate(() => window.entranceAnimations.map((one) => one.startTime));
  expect(new Set(starts).size).toBe(1);
  release();
  await page.waitForURL('**/other');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeEnabled();
  await expect(opening).toHaveCount(0);
  expect(await entrances(page)).toHaveLength(drawn.length);
});

test('a task whose route answers within the entrance joins it where it is', async ({ page }) => {
  await readNothingAhead(page);
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  await slowMotion(page);

  await page
    .locator('#agents-sidebar')
    .getByRole('link', { name: 'Other conversation', exact: true })
    .click();
  await page.waitForURL('**/other');
  await expect(page.locator('[data-task-opening]')).toHaveCount(0);

  const joined = await page.evaluate(() => {
    const [lead, ...rest] = window.entranceAnimations;
    const shown = [...document.querySelectorAll('#agents-workspace > *')];
    return {
      lead: window.entrances[0].taskOpening,
      joined: rest.length,
      sameStart: rest.every((other) => other.startTime === lead.startTime),
      moving: shown.every((element) =>
        element.getAnimations().some((animation) => rest.includes(animation)),
      ),
      opacity: Math.max(...shown.map((element) => Number(getComputedStyle(element).opacity))),
    };
  });
  expect(joined).toMatchObject({ lead: true, sameStart: true, moving: true });
  expect(joined.joined).toBeGreaterThan(0);
  expect(joined.opacity).toBeLessThan(1);
});

test('a dialog that opens as the page fades in ends the entrance at once', async ({ page }) => {
  // It opens over the page once that has taken its outline's place, 60ms into the entrance or
  // later, and is read then and again at the first frame drawn after it.
  await page.addInitScript(() => {
    window.dialogReads = [];
    const openOver = () => {
      if (window.location.pathname !== '/settings/my-settings') {
        setTimeout(openOver, 10);
        return;
      }
      const shown = document.querySelector('#agents-workspace > *')!;
      const dialog = document.createElement('div');
      dialog.setAttribute('role', 'dialog');
      dialog.setAttribute('aria-modal', 'true');
      dialog.style.cssText = 'position: fixed; inset: 0';
      shown.append(dialog);
      const read = () => {
        const { x, y, width, height } = dialog.getBoundingClientRect();
        window.dialogReads.push({
          moving: shown.getAnimations().length,
          opacity: getComputedStyle(shown).opacity,
          dialog: [x, y, width, height],
        });
      };
      read();
      requestAnimationFrame(read);
    };
    const animate = Element.prototype.animate;
    let armed = false;
    Element.prototype.animate = function (this: Element, keyframes, options) {
      const animation = animate.call(this, keyframes, options);
      if (!armed && this.parentElement?.id === 'agents-workspace') {
        armed = true;
        setTimeout(openOver, 60);
      }
      return animation;
    };
  });
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  // Slow enough that the page arrives before the entrance is over, also on a busy machine.
  await slowMotion(page);

  await openSettings(page);
  await page.waitForURL('**/settings/my-settings');
  await expect.poll(() => page.evaluate(() => window.dialogReads.length)).toBe(2);
  const [opening, drawn] = await page.evaluate(() => window.dialogReads);
  expect(opening.moving).toBe(1);
  expect(Number(opening.opacity)).toBeLessThan(1);
  const { width, height } = page.viewportSize()!;
  expect(drawn).toEqual({ moving: 0, opacity: '1', dialog: [0, 0, width, height] });
});

test('moving to the next turn of the conversation keeps the page still', async ({ page }) => {
  await page.goto('/source');
  const box = page.getByRole('textbox', { name: 'Add a follow-up' });
  await box.fill('Add a test for the parser');
  await box.press('Enter');

  await expect(page).toHaveURL(/\/followup-1$/);
  await expect(
    page.getByRole('region', { name: 'Task progress' }).getByText('Waiting to start'),
  ).toBeVisible();
  expect(await entrances(page)).toEqual([]);
});

test('with reduced motion, a page changes at once', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();

  await openSettings(page);
  await page.waitForURL('**/settings/my-settings');
  await expect(page.locator('#agents-workspace > *').first()).toBeVisible();
  expect(await entrances(page)).toEqual([]);
});
