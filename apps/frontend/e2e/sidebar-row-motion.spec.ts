import { type Page } from '@playwright/test';
import { configure, emit } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

// A task that is pinned travels to the pinned rows, and the rows it leaves
// close the gap (`lib/useFlipRows.ts`). The fixture has no pin of its own, so
// the request is answered here; the row moves on that answer. A row that moves
// under a press still opens (`sidebar/useRowPress.ts`).

interface Slide {
  key: string;
  from: string;
  fill: unknown;
}

declare global {
  interface Window {
    slides: Slide[];
  }
}

/** Record every slide a followed row starts, before the app loads. */
async function recordSlides(page: Page) {
  await page.addInitScript(() => {
    window.slides = [];
    const animate = Element.prototype.animate;
    Element.prototype.animate = function (this: Element, keyframes, options) {
      const first = Array.isArray(keyframes) ? keyframes[0] : undefined;
      const key = this.getAttribute('data-flip-key');
      if (key && first && typeof first.transform === 'string') {
        const timing = typeof options === 'object' ? options : {};
        window.slides.push({ key, from: first.transform, fill: timing.fill });
      }
      return animate.call(this, keyframes, options);
    };
  });
}

/**
 * Answers the pin of the fixture's other conversation, and from then on lists
 * it as pinned, as the service would.
 */
async function pinOnRequest(page: Page) {
  let pinnedAt: string | null = null;
  await page.route('**/api/v1/agent/jobs/other/pin', (route) => {
    pinnedAt = new Date().toISOString();
    return route.fulfill({
      json: { thread_id: 'thread-other', pinned: true, pinned_at: pinnedAt },
    });
  });
  await page.route('**/api/v1/agent/conversations?*', async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    for (const row of body.conversations) {
      if (row.job.id === 'other' && pinnedAt) row.job.pinned_at = row.pinned_at = pinnedAt;
    }
    const pinned = new URL(route.request().url()).searchParams.get('pinned');
    // The pinned rows are read last, as they often are on a real network:
    // the row must not wait for them to arrive where it is going.
    if (pinned === 'true' && pinnedAt) await new Promise((done) => setTimeout(done, 1500));
    if (pinned !== null) {
      body.conversations = body.conversations.filter(
        (row: { job: { pinned_at: string | null } }) =>
          Boolean(row.job.pinned_at) === (pinned === 'true'),
      );
    }
    await route.fulfill({ response, json: body });
  });
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});

test('a pinned task slides up to the pinned rows, and its menu still opens beside it', async ({
  page,
}) => {
  await recordSlides(page);
  await pinOnRequest(page);
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  const sidebar = page.locator('#agents-sidebar');
  const row = sidebar.getByRole('link', { name: /^Other conversation/ });
  await expect(row).toBeVisible();
  await settled(sidebar);
  const before = (await row.boundingBox())!;
  expect(await page.evaluate(() => window.slides)).toEqual([]);

  await row.hover();
  await row.locator('..').getByRole('button', { name: 'Pin task', exact: true }).click();

  const pinned = sidebar.getByRole('region', { name: 'Pinned' });
  const moved = pinned.getByRole('link', { name: /^Other conversation/ });
  await expect(moved).toBeVisible();
  // One move: it did not leave its project first, to fade in here later.
  expect(await page.evaluate(() => document.querySelectorAll('[data-exit-ghost]').length)).toBe(0);
  await settled(sidebar);
  const after = (await moved.boundingBox())!;
  expect(after.y).toBeLessThan(before.y);

  // It was drawn from where it had been, and came to rest with nothing left
  // on it: a transform there would carry its menu, which is placed against
  // the window.
  const slides = await page.evaluate(() => window.slides);
  const own = slides.find(
    (slide) => slide.key.includes('other') && !slide.key.startsWith('project:'),
  );
  expect(own, JSON.stringify(slides)).toBeDefined();
  const travelled = Number(/translateY\((-?[\d.]+)px\)/.exec(own!.from)?.[1]);
  expect(Math.abs(travelled - (before.y - after.y))).toBeLessThan(2);
  expect(own!.fill).toBe('none');
  await expect(moved.locator('..')).toHaveCSS('transform', 'none');

  await moved.hover();
  const more = moved.locator('..').getByRole('button', { name: /^More actions for/ });
  await more.click();
  const menu = page.getByRole('menu');
  await expect(menu).toBeVisible();
  await settled(menu);
  const button = (await more.boundingBox())!;
  const panel = (await menu.boundingBox())!;
  expect(Math.abs(panel.y - (button.y + button.height))).toBeLessThan(12);
});

test('with reduced motion a pinned task is simply in its new place', async ({ page }) => {
  await recordSlides(page);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await pinOnRequest(page);
  await page.goto('/source');
  const sidebar = page.locator('#agents-sidebar');
  const row = sidebar.getByRole('link', { name: /^Other conversation/ });
  await row.hover();
  await row.locator('..').getByRole('button', { name: 'Pin task', exact: true }).click();
  await expect(
    sidebar
      .getByRole('region', { name: 'Pinned' })
      .getByRole('link', { name: /^Other conversation/ }),
  ).toBeVisible();
  expect(await page.evaluate(() => window.slides)).toEqual([]);
  await expect(page.locator('[data-exit-ghost]')).toHaveCount(0);
});

test('a pressed row opens although the list moved before the release', async ({
  page,
  request,
}) => {
  await page.goto('/source');
  const sidebar = page.locator('#agents-sidebar');
  const row = sidebar.getByRole('link', { name: 'Other conversation', exact: true });
  await expect(row).toBeVisible();
  await settled(sidebar);
  const { x, y, width, height } = (await row.boundingBox())!;
  const at = { x: x + width / 2, y: y + height / 2 };
  const under = () =>
    page.evaluate(
      ({ x, y }) => document.elementFromPoint(x, y)?.closest('a')?.getAttribute('aria-label'),
      at,
    );
  await page.mouse.move(at.x, at.y);
  await page.mouse.down();

  // A task that started meanwhile joins at the top and pushes the others down.
  const title = 'Started meanwhile';
  await configure(request, { jobs: { newest: { title, updated_at: new Date().toISOString() } } });
  const change = { id: 'newest', thread_id: 'thread-newest', revision: 1, state: 'queued' };
  await emit(request, { job: 'newest', changes: [{ event: 'job', data: change }] });
  await expect(sidebar.getByRole('link', { name: title, exact: true })).toBeVisible();
  await settled(sidebar);
  expect(await under()).toBe('Source conversation');
  await page.mouse.up();
  await expect(page).toHaveURL(/\/other$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Other conversation' })).toBeVisible();
});

test('a click on a row that the open task’s row slides over opens the row under it', async ({
  page,
  request,
}) => {
  await configure(request, { jobs: { last: { title: 'Last conversation' } } });
  // The open task's row stands alone until the list is read, then slides to its end. It stops on
  // the way here.
  await page.addInitScript(() => {
    const animate = Element.prototype.animate;
    Element.prototype.animate = function (this: Element, frames, options) {
      const animation = animate.call(this, frames, options);
      const slides = Array.isArray(frames) && 'transform' in frames[0];
      if (slides && this.querySelector(':scope > [aria-current="page"]')) {
        animation.pause();
        Object.assign(window, { slide: animation });
      }
      return animation;
    };
  });
  await page.goto('/last');
  const sidebar = page.locator('#agents-sidebar');
  const covered = sidebar.getByRole('link', { name: 'Other conversation', exact: true });
  await expect(covered).toBeVisible();
  const { x, y, width, height } = (await covered.boundingBox())!;
  const at = { x: x + width / 2, y: y + height / 2 };
  const onTop = await page.evaluate(({ x, y }) => {
    const top = () => document.elementFromPoint(x, y)?.closest('a')?.getAttribute('aria-label');
    const { slide } = window as unknown as { slide: Animation };
    for (let time = 0; time < 1000 && top() !== 'Last conversation'; time += 5)
      slide.currentTime = time;
    return top();
  }, at);
  expect(onTop).toBe('Last conversation');
  await page.mouse.click(at.x, at.y);
  await expect(page).toHaveURL(/\/other$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Other conversation' })).toBeVisible();
});
