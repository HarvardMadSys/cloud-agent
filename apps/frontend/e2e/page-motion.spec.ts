import { type Page, type Route } from '@playwright/test';
import { chatOnly, connectionList, connectionView, refusedStatus } from './modelConnectionFixtures';
import { playbackRate, settled } from './motion';
import { expect, test } from './network-change';
import { readNothingAhead, taskHeader } from './fixture';

// How the pages around a task answer: Copy's check, where toasts stand and
// how long they stay, what a load that is slow or fast draws meanwhile, and
// the settings sections that open in place.

test.beforeEach(async ({ request, page }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
});
test.afterEach(async ({ request }) => {
  expect((await (await request.get('/__fixture/state')).json()).unknown).toEqual([]);
});

/** Answer `navigator.clipboard`, or refuse it, whatever this page may do. */
async function clipboard(page: Page, works: boolean) {
  await page.addInitScript((allowed) => {
    Object.defineProperty(navigator, 'clipboard', {
      value: {
        writeText: () => (allowed ? Promise.resolve() : Promise.reject(new Error('refused'))),
      },
    });
  }, works);
}

/** Open the fixture's task, with the pointer on its first message's Copy. */
async function openMessage(page: Page) {
  await page.goto('/source');
  const copy = page.getByRole('button', { name: 'Copy message' }).first();
  await expect(copy).toBeAttached();
  await settled(page.locator('body'));
  return copy;
}

const toasts = (page: Page) => page.locator('[data-toasts] .ui-toast');

/** Read `measure` after each painted frame for `ms`. */
function frames<T>(page: Page, ms: number, measure: string) {
  return page.evaluate(
    ([length, source]) =>
      new Promise<unknown[]>((resolve) => {
        const read = new Function(`return (${source})`) as () => unknown;
        const seen: unknown[] = [];
        const channel = new MessageChannel();
        const began = performance.now();
        channel.port1.onmessage = () => {
          seen.push(read());
          if (performance.now() - began > Number(length)) resolve(seen);
          else requestAnimationFrame(() => channel.port2.postMessage(null));
        };
        requestAnimationFrame(() => channel.port2.postMessage(null));
      }),
    [String(ms), measure] as const,
  ) as Promise<T[]>;
}

test('Copy turns into a check for 1.5 s, which a second press starts again', async ({ page }) => {
  await clipboard(page, true);
  const copy = await openMessage(page);
  const mark = copy.locator('[data-copied]');
  await copy.click();
  const first = Date.now();
  await expect(mark).toHaveCount(1);
  await expect(page.getByRole('status').filter({ hasText: 'Message copied' })).toBeAttached();

  await page.waitForTimeout(1000);
  await copy.click();
  // Past the first press's 1.5 s, within the second's.
  await page.waitForTimeout(Math.max(0, first + 1900 - Date.now()));
  await expect(mark).toHaveCount(1);
  await expect(mark).toHaveCount(0);
  expect(Date.now() - first).toBeGreaterThan(2300);
  await expect(toasts(page)).toHaveCount(0);
});

test('toasts stand under the header, slide as others come, and wait under the pointer', async ({
  page,
}) => {
  await clipboard(page, false);
  const copy = await openMessage(page);
  const header = (await taskHeader(page).boundingBox())!;

  await copy.click();
  await expect(toasts(page)).toHaveCount(1);
  await settled(page.locator('[data-toasts]'));
  const first = (await toasts(page).boundingBox())!;
  expect(first.y).toBeGreaterThanOrEqual(header.y + header.height);

  // By keyboard: the toast stands over this first message.
  await copy.press('Enter');
  await expect(toasts(page)).toHaveCount(2);
  // The older one is still where it was, and on its way down.
  const place = page.locator('.ui-toast-place').last();
  expect(
    await place.evaluate((element) =>
      element.getAnimations().map((a) => (a as CSSTransition).transitionProperty),
    ),
  ).toEqual(['transform']);
  await settled(page.locator('[data-toasts]'));
  const [newer, older] = await Promise.all([
    toasts(page).first().boundingBox(),
    toasts(page).last().boundingBox(),
  ]);
  expect(newer!.y).toBeCloseTo(first.y, 0);
  expect(older!.y).toBeCloseTo(newer!.y + newer!.height + 8, 0);

  await toasts(page).last().hover();
  await page.waitForTimeout(4500);
  await expect(toasts(page)).toHaveCount(2);
  await page.mouse.move(5, 5);
  await expect(toasts(page)).toHaveCount(0);
});

test('a toast knows its height at once, also after the others have gone', async ({ page }) => {
  await clipboard(page, false);
  const copy = await openMessage(page);
  for (let round = 0; round < 2; round += 1) {
    const heights = await copy.evaluate((button) => {
      const heights: number[] = [];
      const measure = Element.prototype.getBoundingClientRect;
      Element.prototype.getBoundingClientRect = function (this: Element) {
        const box = measure.call(this);
        if (this.matches('.ui-toast-place')) heights.push(box.height);
        return box;
      };
      (button as HTMLElement).click();
      return new Promise<number[]>((resolve) =>
        setTimeout(() => {
          Element.prototype.getBoundingClientRect = measure;
          resolve(heights);
        }, 300),
      );
    });
    expect(heights.length).toBeGreaterThan(0);
    expect(Math.min(...heights)).toBeGreaterThan(0);
    await expect(toasts(page)).toHaveCount(0);
  }
});

test('on a phone a toast stays under the app’s bar when the task list opens', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await clipboard(page, false);
  const copy = await openMessage(page);
  await copy.click();
  await expect(toasts(page)).toHaveCount(1);
  const toggle = page.locator('#agents-sidebar-toggle');
  await toggle.click();
  await expect(page.locator('#agents-sidebar')).toBeVisible();
  await settled(page.locator('body'));
  const bar = (await page.locator('header', { has: toggle }).boundingBox())!;
  await settled(page.locator('[data-toasts]'));
  expect((await toasts(page).boundingBox())!.y).toBeGreaterThanOrEqual(bar.y + bar.height);
});

test('with reduced motion a toast fades where it stands, and Copy swaps at once', async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await clipboard(page, false);
  const copy = await openMessage(page);
  await copy.click();
  const toast = toasts(page);
  await expect(toast).toBeVisible();
  await expect(toast).toHaveCSS('transform', 'none');
  await expect(toast).toHaveCSS('transition-property', 'opacity');
  await expect(toast).toHaveCSS('transition-duration', '0.16s');
  await expect(copy.locator('svg').first()).toHaveCSS('transition-property', 'none');
});

/** Hold the conversation's read for `wait` ms or until it is over. */
async function slowTask(page: Page, wait: number | Promise<void>) {
  await page.route('**/api/v1/agent/jobs/other/thread**', async (route: Route) => {
    if (typeof wait === 'number') await new Promise((resolve) => setTimeout(resolve, wait));
    else await wait;
    await route.continue();
  });
}

/** What the task's outline looks like now: null without one. */
const OUTLINE = `(() => {
  const bone = document.querySelector('#agents-workspace section:is([data-task-opening], [data-exit-ghost]) [class*="animate-pulse"]');
  if (!bone) return null;
  const view = bone.closest('section');
  const box = view.getBoundingClientRect();
  return {
    seen: getComputedStyle(bone).visibility === 'visible',
    over: view.hasAttribute('data-exit-ghost'),
    inert: [...view.children].every((part) => part.hasAttribute('inert')),
    covers: view.contains(document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2)),
    fading: view.classList.contains('ui-skeleton-out'),
    opacity: Number(getComputedStyle(view).opacity),
    composer: Boolean(document.querySelector('[aria-label="Add a follow-up"]')),
  };
})()`;

interface Outline {
  seen: boolean;
  over: boolean;
  inert: boolean;
  covers: boolean;
  fading: boolean;
  opacity: number;
  composer: boolean;
}

test('a task that is slow to open shows its outline after a moment, then fades it out', async ({
  page,
}) => {
  let answer = () => {};
  await readNothingAhead(page);
  await slowTask(page, new Promise<void>((resolve) => (answer = resolve)));
  await page.clock.install();
  await openMessage(page);
  const outline = () => page.evaluate(OUTLINE) as Promise<Outline | null>;
  // The page's clock stands still, so each step lasts until it has been looked at.
  await page.clock.pauseAt(await page.evaluate(() => Date.now() + 1000));
  await page.locator('#agents-sidebar').getByRole('link', { name: 'Other conversation' }).click();
  // Its place is kept unseen, then it is drawn.
  await expect.poll(outline).toMatchObject({ seen: false, over: false });
  await page.clock.runFor(290);
  expect(await outline()).toMatchObject({ seen: false, over: false });
  await page.clock.runFor(20);
  await expect.poll(outline).toMatchObject({ seen: true, over: false });

  // Once the task is here, it is on the page and in reach under the outline, which takes the
  // clicks while it hides the page.
  answer();
  const over = { seen: true, over: true, inert: true, composer: true };
  await expect.poll(outline).toMatchObject({ ...over, covers: true, fading: false, opacity: 1 });
  // It lets them through as it fades.
  await page.clock.runFor(300);
  await expect.poll(outline).toMatchObject({ ...over, covers: false, fading: true });
  const half = await page.locator('#agents-workspace section.ui-skeleton-out').evaluate((view) => {
    for (const animation of view.getAnimations()) animation.currentTime = 60;
    return Number(getComputedStyle(view).opacity);
  });
  expect(half).toBeGreaterThan(0.05);
  expect(half).toBeLessThan(0.95);
  await page.clock.runFor(200);
  await expect.poll(outline).toBeNull();
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeEnabled();
});

test('leaving a task as it opens takes its outline along', async ({ page }) => {
  await readNothingAhead(page);
  await openMessage(page);
  await slowTask(page, 2000);
  const sidebar = page.locator('#agents-sidebar');
  await sidebar.getByRole('link', { name: 'Other conversation' }).click();
  await expect(page.locator('[data-task-opening]')).toBeVisible();
  await page.waitForTimeout(400);
  await page.getByRole('link', { name: 'New task' }).first().click();
  await expect(page.locator('#new-task-prompt')).toBeVisible();
  await expect(page.locator('#agents-workspace section[data-exit-ghost]')).toHaveCount(0);
});

const REPO = 'fixture/repository';

/** The archive with `count` tasks in it, each answer held for `wait` ms or until it is over. */
async function archive(page: Page, count: number, wait: number | Promise<void> = 0) {
  let left = Array.from({ length: count }, (_, index) => index + 1);
  const job = await (await page.request.get('/api/v1/agent/jobs/other')).json();
  await page.route('**/api/v1/agent/sessions?**', async (route) => {
    const url = new URL(route.request().url());
    if (typeof wait === 'number') await new Promise((resolve) => setTimeout(resolve, wait));
    else await wait;
    await route.fulfill({
      json: {
        sessions: left.slice(0, Number(url.searchParams.get('limit') ?? 50)).map((id) => ({
          thread_id: `archived-${id}`,
          title: `Archived task ${id}`,
          archived_at: '2026-12-01T00:00:00Z',
          can_delete: true,
          job: { ...job, id: `archived-${id}`, repo: REPO, thread_id: `archived-${id}` },
        })),
        total: left.length,
        next_cursor: null,
        projects: left.length ? [{ repo: REPO, count: left.length }] : [],
      },
    });
  });
  for (const action of ['archive', 'delete']) {
    await page.route(`**/api/v1/agent/sessions/${action}`, async (route) => {
      const { thread_ids: ids } = route.request().postDataJSON() as { thread_ids: string[] };
      left = left.filter((id) => !ids.includes(`archived-${id}`));
      await route.fulfill({
        json: {
          thread_ids: ids,
          sessions: ids.map((id) => ({ thread_id: id, archived_at: null })),
        },
      });
    });
  }
}

test('on a phone the archive’s button, which has words, goes under the title', async ({ page }) => {
  await archive(page, 1);
  await page.setViewportSize({ width: 390, height: 800 });
  await page.goto('/archived');
  const remove = page.getByRole('button', { name: 'Permanently delete all' });
  await expect(remove).toBeVisible();
  const title = page.getByRole('heading', { level: 1 });
  const [text, button] = [(await title.boundingBox())!, (await remove.boundingBox())!];
  expect(button.y).toBeGreaterThan(text.y + text.height);
});

test('the archive draws three rows while it is read, and its rows close the gap one leaves', async ({
  page,
}) => {
  // Held until the outline has been looked at, however long that takes.
  let answer = () => {};
  await archive(page, 5, new Promise<void>((resolve) => (answer = resolve)));
  await page.goto('/archived');
  const outline = page.locator('[data-archive-skeleton="shown"]').first();
  await expect(outline).toBeVisible();
  await expect(outline.locator('> div')).toHaveCount(3);
  await expect(
    page.getByRole('status').filter({ hasText: 'Loading archived tasks…' }).first(),
  ).toBeAttached();
  answer();
  await expect(page.getByRole('link', { name: /Archived task 5/ })).toBeVisible();
  await expect(page.locator('[data-archive-skeleton]')).toHaveCount(0);

  const row = page.locator('[data-flip-key="archived-3"]');
  const before = (await row.boundingBox())!.y;
  // Slow enough that a busy machine sees the slide before it is over.
  await playbackRate(page, 0.1);
  // Where the slide starts, is partway and ends, by its own clock: few frames may be drawn.
  const slide = row.evaluate(async (element) => {
    const moving = () =>
      element
        .getAnimations()
        .find(({ effect }) =>
          (effect as KeyframeEffect).getKeyframes().some((frame) => 'transform' in frame),
        );
    const deadline = performance.now() + 10_000;
    let animation = moving();
    while (!animation) {
      if (performance.now() > deadline) throw new Error('The row did not slide.');
      await new Promise(requestAnimationFrame);
      animation = moving();
    }
    const topAt = (time: number) => {
      animation!.currentTime = time;
      return element.getBoundingClientRect().top;
    };
    const end = Number(animation.effect!.getComputedTiming().endTime);
    return { start: topAt(0), partway: topAt(60), rest: topAt(end) };
  });
  await page.getByRole('button', { name: 'Unarchive Archived task 2' }).click();
  await expect(page.locator('[data-flip-key="archived-2"]')).toHaveCount(0);
  const { start, partway, rest } = await slide;
  await expect(page.getByText('1 task returned to its original project')).toBeVisible();
  // It closed the gap from where it was, by way of the places between, and no row said it was
  // loading.
  expect(start).toBeCloseTo(before, 0);
  expect(partway).toBeLessThan(start - 1);
  expect(partway).toBeGreaterThan(rest + 1);
  await expect(page.getByText('Loading archived tasks…')).toHaveCount(0);
});

test('the keyboard goes on to the next archived task when one leaves', async ({ page }) => {
  await archive(page, 4);
  await page.goto('/archived');
  const unarchive = (id: number) =>
    page.getByRole('button', { name: `Unarchive Archived task ${id}`, exact: true });
  await unarchive(2).focus();
  await page.keyboard.press('Enter');
  await expect(unarchive(2)).toHaveCount(0);
  await expect(unarchive(3)).toBeFocused();

  // The list was read again after that, and its buttons could be pressed all along.
  await expect(unarchive(3)).toBeEnabled();
  await expect(unarchive(3)).toBeFocused();

  await page.keyboard.press('Shift+Tab');
  await page.keyboard.press('Enter');
  await page.getByRole('button', { name: 'Permanently delete 1 task' }).focus();
  await page.keyboard.press('Enter');
  await expect(unarchive(3)).toHaveCount(0);
  await expect(unarchive(4)).toBeFocused();
  await expect(unarchive(4)).toBeEnabled();
  await page.keyboard.press('Enter');
  await expect(unarchive(1)).toBeFocused();
});

test('an archive read within the wait draws no outline', async ({ page }) => {
  let answer = () => {};
  await archive(page, 2, new Promise<void>((resolve) => (answer = resolve)));
  await page.clock.install();
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  await page.evaluate(() => {
    (window as unknown as { shown: number }).shown = 0;
    new MutationObserver(() => {
      if (document.querySelector('[data-archive-skeleton="shown"]'))
        (window as unknown as { shown: number }).shown += 1;
    }).observe(document.body, { subtree: true, childList: true, attributes: true });
  });
  const shown = () => page.evaluate(() => (window as unknown as { shown: number }).shown);
  // The page's clock stands still, so the wait is as long on a busy machine.
  await page.clock.pauseAt(await page.evaluate(() => Date.now() + 1000));
  await page.locator('#agents-sidebar a[href="/archived"]').click();
  await expect(page.locator('[data-archive-skeleton="waiting"]').first()).toBeAttached();
  await page.clock.runFor(140);
  expect(await shown()).toBe(0);
  answer();
  await expect(page.getByRole('link', { name: /Archived task 2/ })).toBeVisible();
  await page.clock.runFor(1000);
  expect(await shown()).toBe(0);
});

async function openModels(page: Page) {
  await page.route('**/api/v1/agent/model-connections', (route) =>
    route.fulfill({
      json: connectionList([
        connectionView({
          id: 'mconn_a',
          name: 'Fixture provider',
          base_url: 'https://api.example.com/v1',
          model_status: [chatOnly('model-one'), chatOnly('model-two'), chatOnly('model-three')],
        }),
        connectionView({
          id: 'mconn_b',
          name: 'Second provider',
          base_url: 'https://api.example.org/v1',
          model_status: [refusedStatus('model-four', 'It cannot call tools.')],
        }),
      ]),
    }),
  );
  await page.goto('/settings/models');
  await expect(page.getByText('model-two', { exact: true })).toBeVisible();
  await settled(page.locator('body'));
}

const SECOND_ROW =
  "[...document.querySelectorAll('li')].find((row) => row.textContent.startsWith('model-two'))?.getBoundingClientRect().top";

test('a model’s details open and close with the rows under them moving', async ({ page }) => {
  await openModels(page);
  const details = page.getByRole('button', { name: /model-one/ });
  const [closed] = await frames<number>(page, 0, SECOND_ROW);

  const opening = frames<number>(page, 700, SECOND_ROW);
  await details.click();
  const down = await opening;
  await expect(details).toHaveAttribute('aria-expanded', 'true');
  const open = down.at(-1)!;
  expect(open).toBeGreaterThan(closed + 40);
  expect(down.some((top) => top > closed + 5 && top < open - 5)).toBe(true);
  // Never past either end by more than a pixel: the spring does not bounce.
  expect(Math.max(...down)).toBeLessThanOrEqual(open + 1);

  // Closing, the rows come up from below the list's edge, which lets them show.
  const uncut = frames<string>(
    page,
    700,
    "getComputedStyle(document.querySelector('.ui-rows')).overflowY",
  );
  await details.click();
  expect(await uncut).toContain('visible');
  await expect(page.locator('.ui-rows').first()).toHaveCSS('overflow-y', 'hidden');
  await details.click();
  await settled(page.locator('body'));

  // Pressed twice in a row, it turns round from where it is and ends where it began.
  const twice = frames<number>(page, 900, SECOND_ROW);
  await details.click();
  await page.waitForTimeout(90);
  await details.click();
  const back = await twice;
  expect(back.at(-1)!).toBeCloseTo(open, 0);
  const steps = back.slice(1).map((top, index) => Math.abs(top - back[index]));
  expect(Math.max(...steps)).toBeLessThan((open - closed) * 0.75);
  await expect(page.locator('[data-exit-ghost]')).toHaveCount(0);
});

test('Add connection makes room for its form, and Cancel gives it back', async ({ page }) => {
  // Tall enough that reaching Cancel does not scroll the page.
  await page.setViewportSize({ width: 1280, height: 1400 });
  await openModels(page);
  const first =
    "[...document.querySelectorAll('li')].find((row) => row.textContent.startsWith('model-one'))?.getBoundingClientRect().top";
  const [closed] = await frames<number>(page, 0, first);
  const opening = frames<number>(page, 700, first);
  await page.getByRole('button', { name: 'Add connection', exact: true }).click();
  const down = await opening;
  expect(down.at(-1)!).toBeGreaterThan(closed + 200);
  expect(down.some((top) => top > closed + 20 && top < down.at(-1)! - 20)).toBe(true);
  await expect(page.getByLabel('Connection name', { exact: true })).toBeFocused();

  const closing = frames<number>(page, 700, first);
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
  const up = await closing;
  expect(up.at(-1)!).toBeCloseTo(closed, 0);
  expect(up.some((top) => top > closed + 20 && top < down.at(-1)! - 20)).toBe(true);
  await expect(page.getByRole('button', { name: 'Add connection', exact: true })).toBeFocused();
});

test('with reduced motion details are laid out at once and only fade', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await openModels(page);
  const details = page.getByRole('button', { name: /model-one/ });
  const [closed] = await frames<number>(page, 0, SECOND_ROW);
  const opening = frames<number>(page, 400, SECOND_ROW);
  await details.click();
  const tops = new Set((await opening).map(Math.round));
  expect([...tops].filter((top) => top !== Math.round(closed))).toHaveLength(1);
  await details.click();
  await expect(page.locator('[data-exit-ghost]')).toHaveCount(0);
});

test('the avatar’s explanation fades out as it closes, and stays findable', async ({ page }) => {
  await page.goto('/settings/my-settings');
  const summary = page.getByText('How your avatar is generated');
  await settled(page.locator('body'));
  await summary.click();
  const body = page.locator('details [data-disclosure-body]');
  await expect(body).toBeVisible();
  await settled(page.locator('body'));
  const ghosts = frames<number>(
    page,
    120,
    'document.querySelectorAll("#agents-workspace [data-exit-ghost]").length',
  );
  await summary.click();
  expect(Math.max(...(await ghosts))).toBeGreaterThan(0);
  await expect(page.locator('[data-exit-ghost]')).toHaveCount(0);
  await expect(body).toBeHidden();
  await expect(body).not.toHaveAttribute('hidden');
});

test('a theme chosen in one tab reaches the others without a reload', async ({ page, context }) => {
  await page.goto('/settings/my-settings');
  await page.evaluate(() => localStorage.setItem('agents.theme', 'light'));
  await page.reload();
  const html = page.locator('html');
  await expect(html).not.toHaveClass(/dark/);
  const other = await context.newPage();
  await other.goto('/settings/my-settings');
  await other.evaluate(() => localStorage.setItem('agents.theme', 'dark'));
  await expect(html).toHaveClass(/dark/);
  await other.close();
});
