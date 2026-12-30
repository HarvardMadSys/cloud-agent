import { type Page } from '@playwright/test';
import { ago, configure } from './fixture';
import { barSlide, playbackRate, pressTwice, settled } from './motion';
import { expect, test } from './network-change';

// How the task list opens, closes and marks its rows: a project's rows and the
// search panel arrive and leave while what is below them moves
// (`lib/useFlipRows.ts`, `lib/inPlace.ts`), the open task's bar slides between
// rows, and an archive can neither hit a second row nor be final.

const SECOND = 'fixture/second';

/** Two projects: the fixture's, and one of three tasks. Archiving is answered here. */
async function twoProjects(page: Page) {
  const archived = new Set<string>();
  let version = 0;
  await page.route('**/api/v1/tasks/*', (route) => {
    if (route.request().method() !== 'PATCH') return route.fallback();
    const id = route.request().url().split('/').at(-1)!;
    const off = !route.request().postDataJSON().archived;
    if (off) archived.delete(id);
    else archived.add(id);
    version += 1;
    return route.fulfill({
      json: { thread_id: `thread-${id}`, archived: !off, archived_at: off ? null : 'now' },
    });
  });
  await page.route('**/api/v1/task-groups*', async (route) => {
    const response = await route.fetch();
    const { projects } = await response.json();
    const token = `${projects[0].refresh_token} ${version}`;
    const first = { ...projects[0], refresh_token: token, membership_token: token };
    await route.fulfill({
      response,
      json: { projects: [first, { ...first, repo: SECOND, task_count: 3 }] },
    });
  });
  await page.route('**/api/v1/search/tasks?*', async (route) => {
    const params = new URL(route.request().url()).searchParams;
    const response = await route.fetch();
    const { conversations } = await response.json();
    const extra = ['one', 'two', 'three'].map((name) => ({
      ...conversations[0],
      title: `Extra ${name}`,
      job: { ...conversations[0].job, id: name, thread_id: `thread-${name}`, repo: SECOND },
    }));
    const all = [...conversations, ...extra].filter((row) => !archived.has(row.job.id));
    const repo = params.get('repo');
    await route.fulfill({
      response,
      json: {
        conversations:
          params.get('pinned') === 'true'
            ? []
            : all.filter((row) => !repo || row.job.repo === repo),
        next_cursor: null,
      },
    });
  });
  return archived;
}

async function openTask(page: Page) {
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  const sidebar = page.locator('#agents-sidebar');
  await expect(sidebar.getByRole('link', { name: 'Other conversation' })).toBeVisible();
  await expect(sidebar.getByRole('button', { name: /second/, expanded: false })).toBeVisible();
  await settled(sidebar);
  return sidebar;
}

interface Frame {
  at: number;
  /** The top of each thing asked for; null while it is not drawn. */
  tops: (number | null)[];
  copies: number;
}

/**
 * Presses `press` (a selector clicked) and reads where each of `watch` is
 * drawn after every paint for `length` ms. A frame's
 * callback runs before the observers that set things moving, so positions are
 * read from a message posted there, which comes after the paint.
 */
function sample(page: Page, press: string, watch: string[], { length = 700 } = {}) {
  return page.evaluate(
    ([selector, watched, ms]) =>
      new Promise<Frame[]>((resolve) => {
        const frames: Frame[] = [];
        const channel = new MessageChannel();
        const read = () => ({
          at: performance.now() - start,
          tops: watched.map(
            (one) =>
              [...document.querySelectorAll(one)]
                .find((element) => !element.closest('[data-exit-ghost]'))
                ?.getBoundingClientRect().top ?? null,
          ),
          copies: document.querySelectorAll('#agents-sidebar [data-exit-ghost]').length,
        });
        let start = performance.now();
        frames.push(read());
        channel.port1.onmessage = () => {
          frames.push(read());
          if (performance.now() - start > ms) resolve(frames);
          else requestAnimationFrame(() => channel.port2.postMessage(0));
        };
        start = performance.now();
        setTimeout(() => document.querySelector<HTMLElement>(selector)!.click(), 0);
        requestAnimationFrame(() => channel.port2.postMessage(0));
      }),
    [press, watch, length] as const,
  );
}

const largestStep = (tops: (number | null)[]) =>
  Math.max(...tops.slice(1).map((top, index) => Math.abs((top ?? NaN) - (tops[index] ?? NaN))));

const FIRST_HEADING = '[data-flip-key="project:fixture/repository"] button';
const SECOND_ROW = `[data-flip-key="project:${SECOND}"]`;
const BAR = '#agents-sidebar [data-active-row-bar]';

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});

test('a project closes and opens with the rows below moving, its heading still', async ({
  page,
}) => {
  await twoProjects(page);
  const sidebar = await openTask(page);

  for (const closing of [true, false]) {
    const frames = await sample(page, FIRST_HEADING, [FIRST_HEADING, SECOND_ROW]);
    const heading = frames.map(({ tops }) => tops[0]);
    const below = frames.map(({ tops }) => tops[1]!);
    expect(Math.max(...(heading as number[])) - Math.min(...(heading as number[]))).toBeLessThan(1);
    const travelled = Math.abs(below.at(-1)! - below[0]);
    expect(travelled).toBeGreaterThan(60);
    // It is drawn on the way, not only at the two ends.
    const between = below.filter(
      (top) => Math.abs(top - below[0]) > 2 && Math.abs(top - below.at(-1)!) > 2,
    );
    expect(between.length).toBeGreaterThan(3);
    expect(frames.some(({ copies }) => copies === 1)).toBe(closing);
    expect(frames.at(-1)!.copies).toBe(0);
    await expect(sidebar.getByRole('link', { name: 'Other conversation' })).toHaveCount(
      closing ? 0 : 1,
    );
  }
  // Nothing is left on the rows: a menu in one is placed against the window.
  await expect(page.locator(SECOND_ROW)).toHaveCSS('transform', 'none');
});

test('a project closed and opened again at once turns back without a jump', async ({ page }) => {
  await twoProjects(page);
  const sidebar = await openTask(page);
  const [closing, opening] = await pressTwice(
    page.locator(FIRST_HEADING).first(),
    page.locator(SECOND_ROW),
  );
  expect(closing.startsAt).toBeCloseTo(closing.pressedAt, 0);
  expect(closing.endsAt).toBeLessThan(closing.pressedAt - 60);
  // The rows below never reached the closed position, and go back from where they had got to.
  expect(opening.pressedAt).toBeLessThan(closing.pressedAt - 2);
  expect(opening.pressedAt).toBeGreaterThan(closing.endsAt + 2);
  expect(opening.startsAt).toBeCloseTo(opening.pressedAt, 0);
  expect(opening.endsAt).toBeCloseTo(closing.pressedAt, 0);
  await settled(sidebar);
  expect((await page.locator(SECOND_ROW).boundingBox())!.y).toBeCloseTo(closing.pressedAt, 0);
  await expect(sidebar.locator('[data-exit-ghost]')).toHaveCount(0);
});

test('a project closed at the end of a scrolled list brings its heading down smoothly', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 440 });
  await twoProjects(page);
  const sidebar = await openTask(page);
  await sidebar.getByRole('button', { name: /second/ }).click();
  await expect(sidebar.getByRole('link', { name: 'Extra three', exact: true })).toBeAttached();
  await settled(sidebar);
  const heading = `${SECOND_ROW} button[aria-expanded]`;
  const scrolled = await page.locator(SECOND_ROW).evaluate((element) => {
    const list = element.closest('.overflow-y-auto')!;
    list.scrollTop = list.scrollHeight;
    return list.scrollTop;
  });
  expect(scrolled).toBeGreaterThan(40);
  await page.waitForTimeout(50);

  // The list becomes shorter than it is scrolled to, so the browser moves all of it down.
  const frames = await sample(page, heading, [heading]);
  const tops = frames.map(({ tops: [top] }) => top!);
  const travelled = tops.at(-1)! - tops[0];
  expect(travelled).toBeGreaterThan(40);
  const between = tops.filter((top) => top - tops[0] > 2 && tops.at(-1)! - top > 2);
  expect(between.length).toBeGreaterThan(3);
  expect(largestStep(tops)).toBeLessThan(travelled * 0.6);
});

test('with reduced motion a project fades and the rows below are simply in place', async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await twoProjects(page);
  await openTask(page);
  const frames = await sample(page, FIRST_HEADING, [SECOND_ROW]);
  const places = new Set(frames.map(({ tops }) => Math.round(tops[0]!)));
  expect(places.size).toBe(2);
  expect(frames.some(({ copies }) => copies === 1)).toBe(true);
  expect(frames.at(-1)!.copies).toBe(0);
});

test('a family folds and unfolds with the rows below moving, and lands as one where it is dragged', async ({
  page,
  request,
}) => {
  const fork = (title: string, from: string, minutes: number) => ({
    title,
    forked_from_job_id: from,
    updated_at: ago(minutes * 60),
  });
  await configure(request, {
    jobs: {
      source: { title: 'First task', updated_at: ago(60) },
      f1: fork('Fork one', 'source', 2),
      f2: fork('Fork two', 'f1', 3),
      f3: fork('Fork three', 'source', 4),
      f4: fork('Fork four', 'source', 5),
      other: { title: 'Other task', updated_at: ago(3600) },
    },
  });
  await page.goto('/other');
  const sidebar = page.locator('#agents-sidebar');
  await expect(sidebar.locator('a[href="/f4"]')).toBeVisible();
  await settled(sidebar);
  const fold = '[aria-label="Forks of First task"]';
  const below = '[data-flip-key]:has(> a[href="/other"])';

  for (const folding of [true, false]) {
    const frames = await sample(page, fold, [fold, below]);
    const tops = frames.map((frame) => frame.tops[1]!);
    expect(new Set(frames.map((frame) => Math.round(frame.tops[0]!))).size).toBe(1);
    expect(Math.abs(tops.at(-1)! - tops[0])).toBeGreaterThan(130);
    const between = tops.filter(
      (top) => Math.abs(top - tops[0]) > 2 && Math.abs(top - tops.at(-1)!) > 2,
    );
    expect(between.length).toBeGreaterThan(3);
    // All four forks fade, more than would in a change that is no fold.
    expect(Math.max(...frames.map(({ copies }) => copies))).toBe(folding ? 4 : 0);
    expect(frames.at(-1)!.copies).toBe(0);
  }

  await page.emulateMedia({ reducedMotion: 'reduce' });
  for (let turn = 0; turn < 2; turn += 1) {
    const frames = await sample(page, fold, [below], { length: 400 });
    expect(new Set(frames.map(({ tops }) => Math.round(tops[0]!))).size).toBe(2);
    expect(frames.every(({ copies }) => copies === 0)).toBe(true);
  }
  await page.emulateMedia({ reducedMotion: null });

  await sidebar.getByRole('button', { name: 'Search and filter tasks', exact: true }).click();
  await sidebar.getByRole('button', { name: 'View options' }).click();
  await page.getByRole('menuitemradio', { name: 'Manual' }).click();
  await page.keyboard.press('Escape');
  await settled(sidebar);
  const order = () =>
    sidebar
      .locator('[data-flip-key] > a[href]')
      .evaluateAll((links) => links.map((link) => link.getAttribute('href')));
  const family = ['/source', '/f1', '/f2', '/f3', '/f4'];
  expect(await order()).toEqual([...family, '/other']);
  const target = sidebar.locator('a[href="/other"]');
  const { height } = (await target.boundingBox())!;
  await sidebar
    .locator('a[href="/source"]')
    .dragTo(target, { targetPosition: { x: 60, y: height - 4 } });
  await expect.poll(order).toEqual(['/other', ...family]);
  await settled(sidebar);
  // Dropped on the family's last fork, a task lands below the family.
  await target.dragTo(sidebar.locator('a[href="/f4"]'), { targetPosition: { x: 60, y: 6 } });
  await expect.poll(order).toEqual([...family, '/other']);
});

test('the bar slides from the open task to Archived at the foot, and back to a task', async ({
  page,
}) => {
  await twoProjects(page);
  const sidebar = await openTask(page);
  const archivedLink = sidebar.getByRole('link', { name: 'Archived', exact: true });
  const down = await barSlide(archivedLink);
  expect(Math.abs(down.startsAt - down.pressedAt)).toBeLessThan(1);
  expect(down.endsAt - down.startsAt).toBeGreaterThan(100);
  await expect(page).toHaveURL(/\/archived$/);
  await expect(archivedLink).toHaveAttribute('aria-current', 'page');
  await settled(sidebar);
  // Back from the foot it starts at the lower edge of the list that scrolls.
  const up = await barSlide(sidebar.getByRole('link', { name: 'Other conversation' }));
  expect(up.startsAt - up.endsAt).toBeGreaterThan(100);
  await expect(page.locator(BAR)).toHaveCount(1);
});

test('the search panel has focus at once, and Escape half way turns it back', async ({ page }) => {
  await twoProjects(page);
  const sidebar = await openTask(page);
  const before = (await page.locator(SECOND_ROW).boundingBox())!;
  const button = sidebar.getByRole('button', { name: 'Search and filter tasks', exact: true });

  const during = await button.evaluate(async (element) => {
    (element as HTMLElement).click();
    await Promise.resolve();
    const field = document.activeElement as HTMLElement;
    const focused = field.getAttribute('aria-label');
    await new Promise((done) => setTimeout(done, 90));
    const panel = field.closest<HTMLElement>('.mb-3')!;
    const arriving = Number(getComputedStyle(panel).opacity);
    field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await new Promise((done) => requestAnimationFrame(done));
    const copy = document.querySelector<HTMLElement>('#agents-sidebar [data-leaving="search"]');
    return {
      focused,
      arriving,
      leaving: copy && Number(getComputedStyle(copy).opacity),
      inert: copy?.hasAttribute('inert'),
    };
  });
  expect(during.focused).toBe('Search tasks');
  expect(during.arriving).toBeGreaterThan(0);
  expect(during.arriving).toBeLessThan(1);
  // It leaves from where it had got to.
  expect(during.leaving).toBeLessThanOrEqual(during.arriving + 0.01);
  expect(during.inert).toBe(true);
  await expect(button).toBeFocused();
  await expect(sidebar.getByRole('textbox', { name: 'Search tasks' })).toHaveCount(0);
  await expect(page.locator('#agents-sidebar [data-exit-ghost]')).toHaveCount(0);
  await settled(sidebar);
  expect((await page.locator(SECOND_ROW).boundingBox())!.y).toBeCloseTo(before.y, 0);
});

test('a second click where an archived row was archives nothing, and Undo brings the row back', async ({
  page,
}) => {
  const archived = await twoProjects(page);
  await page.clock.install();
  const sidebar = await openTask(page);
  await sidebar.getByRole('button', { name: /second/ }).click();
  const row = (name: string) => sidebar.getByRole('link', { name: `Extra ${name}`, exact: true });
  await expect(row('one')).toBeVisible();
  await settled(sidebar);

  await row('one').hover();
  const action = (name: string) =>
    row(name).locator('..').getByRole('button', { name: 'Archive task', exact: true });
  const at = (await action('one').boundingBox())!;
  const x = at.x + at.width / 2;
  const y = at.y + at.height / 2;
  // The page's timers stop here, so how long the buttons stay off is not a race with this machine.
  // The rows still move: their animations do not run on timers.
  await page.clock.pauseAt(await page.evaluate(() => Date.now() + 1_000));
  await page.mouse.move(x, y);
  await page.mouse.click(x, y);
  await expect(sidebar.locator('a[href="/one"]')).toHaveCount(0);
  await settled(sidebar);
  // Clicked again there well after the next row has come to rest.
  await page.clock.runFor(640);
  const second = await page.evaluate(
    ([left, top]) => {
      const button = document.elementFromPoint(left, top)?.closest('button');
      button?.click();
      return { label: button?.ariaLabel, disabled: button?.disabled };
    },
    [x, y],
  );
  expect(second).toEqual({ label: 'Archive task', disabled: true });
  await page.clock.resume();
  // The pointer has not moved, and the button works again.
  await expect(action('two')).toBeEnabled();
  expect([...archived]).toEqual(['one']);
  expect(page.url()).toMatch(/\/source$/);

  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(row('one')).toBeVisible();
  expect([...archived]).toEqual([]);
});

test('Undo with the mouse leaves the list where it is scrolled, and no row with its buttons showing', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 360 });
  await twoProjects(page);
  const sidebar = await openTask(page);
  await sidebar.getByRole('button', { name: /second/ }).click();
  const row = (name: string) => sidebar.getByRole('link', { name: `Extra ${name}`, exact: true });
  await expect(row('two')).toBeAttached();
  await settled(sidebar);
  await row('two').hover();
  await row('two').locator('..').getByRole('button', { name: 'Archive task', exact: true }).click();
  await expect(row('two')).toHaveCount(0);
  await settled(sidebar);
  const scroll = (to?: number) =>
    page.locator(SECOND_ROW).evaluate((element, top) => {
      const list = element.closest('.overflow-y-auto')!;
      if (top !== undefined) list.scrollTop = top;
      return list.scrollTop;
    }, to);
  await scroll(0);
  await expect(row('three')).not.toBeInViewport();

  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(row('two')).toBeAttached();
  await settled(sidebar);
  expect(await scroll()).toBe(0);
  expect(
    await page.evaluate(() => Boolean(document.activeElement?.closest('#agents-sidebar'))),
  ).toBe(false);
  for (const action of await sidebar.locator('[data-row-action]').all()) {
    await expect(action).toHaveCSS('opacity', '0');
  }
});

test('from the keyboard, Undo has focus after an archive, and Escape goes back to the list', async ({
  page,
}) => {
  await twoProjects(page);
  const sidebar = await openTask(page);
  const other = sidebar.getByRole('link', { name: 'Other conversation' });
  const more = other.locator('..').getByRole('button', { name: /^More actions for/ });
  await sidebar.getByRole('link', { name: 'New task', exact: true }).focus();
  await page.keyboard.press('Tab');
  while (!(await more.evaluate((element) => element === document.activeElement))) {
    await page.keyboard.press('Tab');
  }
  await page.keyboard.press('Enter');
  await page.getByRole('menuitem', { name: 'Archive task' }).focus();
  await page.keyboard.press('Enter');

  const undo = page.getByRole('button', { name: 'Undo', exact: true });
  await expect(undo).toBeFocused();
  await expect(other).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(undo).toHaveCount(0);
  expect(
    await page.evaluate(() => Boolean(document.activeElement?.closest('#agents-sidebar'))),
  ).toBe(true);
});

test('an archive that is refused is tried again from its notice, and focus stays with its row', async ({
  page,
}) => {
  await twoProjects(page);
  let refusals = 0;
  await page.route('**/api/v1/tasks/other', (route) => {
    if (route.request().method() !== 'PATCH') return route.fallback();
    refusals += 1;
    if (refusals > 1) return route.fallback();
    return route.fulfill({ status: 409, json: { detail: 'The task is still being saved.' } });
  });
  const sidebar = await openTask(page);
  const more = sidebar.getByRole('button', { name: 'More actions for Other conversation' });
  await more.focus();
  await page.keyboard.press('Enter');
  await page.getByRole('menuitem', { name: 'Archive task' }).focus();
  await page.keyboard.press('Enter');

  const notice = page.locator('[data-toasts]').getByRole('alert');
  await expect(notice).toHaveText(/The task is still being saved\..*Other conversation.*Retry$/);
  await expect(more).toBeFocused();
  const retry = notice.getByRole('button', { name: 'Retry' });
  await retry.focus();
  await page.keyboard.press('Enter');
  // Focus went back to the row, and the archive took it from there to Undo.
  await expect(more).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Undo', exact: true })).toBeFocused();
});

test('the open task’s bar slides from one row to the next', async ({ page }) => {
  await twoProjects(page);
  await openTask(page);
  const link = '#agents-sidebar a[href="/other"]';
  await playbackRate(page, 0.1);
  const frames = await sample(page, link, [BAR, link], { length: 1000 });
  await playbackRate(page, 1);
  await settled(page.locator('#agents-sidebar'));
  const bar = frames.map(({ tops }) => tops[0]!);
  const [from, to] = [bar[0], (await page.locator(BAR).boundingBox())!.y];
  expect(Math.abs(to - from)).toBeGreaterThan(20);
  expect(
    bar.filter((top) => Math.abs(top - from) > 1 && Math.abs(top - to) > 1).length,
  ).toBeGreaterThan(2);
  await page.waitForURL('**/other');
  // It is in its row, so it goes where the row goes.
  await expect(page.locator(`${link} [data-active-row-bar]`)).toHaveCount(1);
});

test('a list opened again shows its rows in the first frame, with no loading line', async ({
  page,
}) => {
  await twoProjects(page);
  const sidebar = await openTask(page);
  await sidebar.getByRole('button', { name: 'Collapse task list' }).click();
  await expect(sidebar).toHaveCount(0);
  const seen = await page.evaluate(
    () =>
      new Promise<string[]>((resolve) => {
        const texts: string[] = [];
        const read = () => {
          texts.push(document.getElementById('agents-sidebar')?.innerText ?? '');
          if (texts.length > 40) resolve(texts);
          else requestAnimationFrame(read);
        };
        document.getElementById('agents-sidebar-toggle')!.click();
        requestAnimationFrame(read);
      }),
  );
  const drawn = seen.filter((text) => text !== '');
  expect(drawn.length).toBeGreaterThan(30);
  expect(drawn.every((text) => text.includes('Other conversation'))).toBe(true);
  expect(drawn.some((text) => text.includes('Loading'))).toBe(false);
});

test('a submenu of the account menu grows from its row and fades out like the menu', async ({
  page,
}) => {
  await page.goto('/');
  await page.getByRole('button', { name: /^Account menu/ }).click();
  const parent = page.getByRole('menuitem', { name: 'Appearance' });
  await settled(page.getByRole('menu', { name: 'Account menu' }));
  await parent.hover();
  const submenu = page.getByRole('menu', { name: 'Appearance' });
  await expect(submenu).toBeVisible();
  expect(await submenu.evaluate((element) => getComputedStyle(element).animationName)).toContain(
    'ui-pop-in',
  );
  await settled(submenu);
  await expect(submenu).toHaveCSS('transform', 'none');
  const row = (await parent.boundingBox())!;
  const panel = (await submenu.boundingBox())!;
  const origin = await submenu.evaluate((element) => element.style.transformOrigin);
  const [originX, originY] = origin.split(' ').map(Number.parseFloat);
  expect(originX).toBe(0);
  expect(Math.abs(panel.y + originY - (row.y + row.height / 2))).toBeLessThan(2);

  // The next submenu arrives as this one leaves.
  const copies = page.evaluate(
    () =>
      new Promise<number>((resolve) => {
        new MutationObserver((_records, observer) => {
          const copy = document.querySelectorAll('body > [data-exit-ghost]').length;
          if (!copy) return;
          observer.disconnect();
          resolve(copy);
        }).observe(document.body, { childList: true });
      }),
  );
  await page.getByRole('menuitem', { name: 'Language' }).hover();
  await expect(page.getByRole('menu', { name: 'Language' })).toBeVisible();
  expect(await copies).toBe(1);
  await expect(submenu).toHaveCount(0);
});
