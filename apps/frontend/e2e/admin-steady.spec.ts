import type { Page, Route } from '@playwright/test';
import {
  heldAdministrator,
  PAGES,
  readsOf,
  settings,
  step,
  watchShifts,
  type AdminPath,
  type Read,
  type Size,
} from './adminPages';
import { expect, test } from './network-change';

declare global {
  interface Window {
    outlineFrames: { name: string; opacity: number }[][];
  }
}

const DESKTOP = { width: 1084, height: 685 };
const PHONE = { width: 400, height: 760 };

const ALARM = {
  alarm: 'execution_unconfigured',
  queue: { control_signing_key_missing: 1, control_signing_key_in_environment: 1 },
};

/**
 * Timers of three seconds or more never fire. A page stops waiting for a read that hangs after
 * that long, and a slow machine may hold the last answer back for longer.
 */
async function withoutLongTimers(page: Page) {
  await page.addInitScript(() => {
    const setTimer = window.setTimeout.bind(window);
    window.setTimeout = ((run: TimerHandler, delay = 0, ...rest: unknown[]) =>
      setTimer(run, delay >= 3_000 ? 2 ** 30 : delay, ...rest)) as typeof window.setTimeout;
  });
}

/** Opens the page with every read held, then answers them one at a time in the order given. */
async function openInTurn(
  page: Page,
  address: string,
  order: Read[],
  size: Size,
  replies: Partial<Record<Read, unknown>> = {},
) {
  const reads = await heldAdministrator(page, size, replies);
  await withoutLongTimers(page);
  await watchShifts(page);
  await page.goto(address);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  // The outline is on screen before anything answers, so what replaces it can move it.
  // The settings tabs with cards of their own say so in a line instead.
  if (!address.includes('?tab='))
    await expect(page.locator('[data-outline]').first()).toBeVisible();
  for (const read of order) {
    await step(page, read);
    await reads.answer(read);
  }
  await expect(page.locator('[data-outline]')).toHaveCount(0);
  await step(page, 'end');
  return reads;
}

const turnsNotStarting = (page: Page) =>
  page.getByRole('alert').filter({ hasText: 'Turns are not starting.' });

/** Nothing has moved, with what did in the message, and the page has not grown sideways. */
async function expectSteady(page: Page) {
  const beyond = await page
    .locator('#agents-workspace')
    .evaluate((main) => main.scrollWidth - main.clientWidth);
  expect(beyond, 'how far the page scrolls sideways').toBe(0);
  const shifts = await page.evaluate(() => window.layoutShifts);
  const total = shifts.reduce((sum, { value }) => sum + value, 0);
  expect(total, JSON.stringify(shifts, null, 1)).toBeLessThan(0.01);
}

for (const [name, viewport] of [
  ['desktop', DESKTOP],
  ['400 px', PHONE],
] as const) {
  test.describe(name, () => {
    test.use({ viewport });

    for (const path of Object.keys(PAGES) as AdminPath[]) {
      test(`${path} stays where it is as each read answers, with many rows`, async ({ page }) => {
        await openInTurn(page, path, readsOf(path), 'many');
        await expectSteady(page);
      });

      test(`${path} stays where it is as each read answers, with none`, async ({ page }) => {
        await openInTurn(page, path, readsOf(path).reverse(), 'none');
        await expectSteady(page);
      });

      test(`${path} is not pushed down by the console's notices`, async ({ page }) => {
        const order = [...PAGES[path], 'settings', 'queue'] as Read[];
        const replies = { queue: ALARM, settings: settings(true) };
        await openInTurn(page, path, order, 'few', replies);
        if (path === '/admin') {
          // It has a line for each in the place of a notice.
          const line = page.getByRole('link', { name: 'Set up: Turns are not starting' });
          await expect(line).toBeInViewport({ ratio: 1 });
          await expect(page.getByText('Not set up: Account mail links')).toBeInViewport();
          await expect(turnsNotStarting(page)).toHaveCount(0);
        } else {
          await expect(turnsNotStarting(page)).toBeInViewport({ ratio: 1 });
          await expect(page.getByRole('link', { name: 'Open Settings' })).toBeInViewport();
        }
        await expectSteady(page);
      });
    }

    for (const tab of ['versions', 'sandbox', 'compute'])
      test(`the ${tab} settings stay where they are as each read answers`, async ({ page }) => {
        const order = readsOf('/admin/settings').reverse();
        await openInTurn(page, `/admin/settings?tab=${tab}`, order, 'few');
        await expectSteady(page);
      });
  });
}

test('the counts of many accounts leave the account state its place in their row', async ({
  page,
}) => {
  await page.setViewportSize(DESKTOP);
  const reads = await heldAdministrator(page, 'many');
  await page.goto('/admin/users');
  const views = page.getByRole('group', { name: 'Account counts' });
  const state = page.getByRole('combobox', { name: 'Account state' });
  const before = (await state.boundingBox())!;
  await reads.answer('accounts');
  await expect(views.getByRole('button', { name: 'All 132' })).toBeVisible();
  expect(await state.boundingBox()).toEqual(before);
  const row = (await views.boundingBox())!;
  expect(Math.abs(before.y + before.height / 2 - (row.y + row.height / 2))).toBeLessThanOrEqual(1);
});

test.describe('a list that is read again', () => {
  test.use({ viewport: DESKTOP });

  test('the next page of users keeps the page buttons in place', async ({ page }) => {
    await openInTurn(page, '/admin/users', readsOf('/admin/users'), 'many');
    const next = page.getByRole('button', { name: 'Next', exact: true });
    await next.scrollIntoViewIfNeeded();
    const before = await next.boundingBox();
    await page.route('**/api/v1/admin/accounts?*', () => {});
    await next.click();
    await expect(page.locator('[data-outline] tbody tr')).toHaveCount(50);
    expect(await next.boundingBox()).toEqual(before);
  });

  test('a refresh of the sandboxes says so without pushing the table', async ({ page }) => {
    await openInTurn(page, '/admin/sandboxes', readsOf('/admin/sandboxes'), 'few');
    const table = page.getByRole('region', { name: 'Sandboxes table' });
    const before = await table.boundingBox();
    await page.route('**/api/admin/agent/sandboxes?*', () => {});
    await page.getByRole('button', { name: 'Refresh', exact: true }).click();
    await expect(page.getByText('Refreshing running sandboxes…')).toBeVisible();
    expect(await table.boundingBox()).toEqual(before);
  });
});

test('notices known from one page are at the foot of the next as it opens', async ({ page }) => {
  await page.setViewportSize(DESKTOP);
  const replies = { queue: ALARM, settings: settings(true) };
  await openInTurn(page, '/admin/users', readsOf('/admin/users'), 'few', replies);
  const setup = page.getByText('Administrator setup required: Account mail links.');
  const place = async () => [await turnsNotStarting(page).boundingBox(), await setup.boundingBox()];
  const before = await place();
  await page.evaluate(() => {
    window.layoutShifts = [];
    window.layoutStep = 'Servers';
  });
  await page
    .getByRole('navigation', { name: 'Admin sections' })
    .getByRole('link', { name: 'Servers', exact: true })
    .click();
  // Its own reads are still held, so only the shared answers can show the notices.
  await expect(page.getByRole('heading', { name: 'Servers', level: 1 })).toBeVisible();
  await expect(page.locator('[data-outline="admin:servers"]')).toBeVisible();
  expect(await place()).toEqual(before);
  await step(page, 'end');
  await expectSteady(page);
});

/** What each page is called in the console's own links. */
const NAMES = {
  '/admin': 'Overview',
  '/admin/users': 'Users',
  '/admin/hosts': 'Servers',
  '/admin/sandboxes': 'Sandboxes',
  '/admin/database': 'Database',
  '/admin/settings': 'Settings',
} satisfies Record<AdminPath, string>;

/** Which outlines were drawn, frame by frame, and how opaque each was. */
async function watchOutlines(page: Page) {
  await page.evaluate(() => {
    window.outlineFrames = [];
    const opacity = (element: Element) => {
      let total = 1;
      for (let at: Element | null = element; at; at = at.parentElement)
        total *= Number(getComputedStyle(at).opacity);
      return total;
    };
    const look = () => {
      const drawn = [
        ...document.querySelectorAll('[data-outline], .admin-canvas [role=status] + [aria-hidden]'),
      ].filter((element) => !element.closest('.invisible'));
      window.outlineFrames.push(
        [...new Set(drawn)].map((element) => ({
          name: element.getAttribute('data-outline') ?? 'opening',
          opacity: opacity(element),
        })),
      );
      requestAnimationFrame(look);
    };
    requestAnimationFrame(look);
  });
}

test.describe("a page opened from the console's links", () => {
  test.use({ viewport: DESKTOP });

  for (const path of Object.keys(PAGES) as AdminPath[])
    test(`${path} goes on from the outline drawn at the click`, async ({ page }) => {
      const reads = await heldAdministrator(page, 'few');
      await withoutLongTimers(page);
      await watchShifts(page);
      let release!: () => void;
      const released = new Promise<void>((resolve) => {
        release = resolve;
      });
      await page.route(
        (url) => url.pathname === path,
        async (route: Route) => {
          if (route.request().headers().rsc !== '1') return route.fallback();
          await released;
          return route.continue().catch(() => undefined);
        },
      );
      await page.goto(path === '/admin/database' ? '/admin/users' : '/admin/database');
      await expect(page.locator('[data-outline]')).toBeVisible();
      await step(page, 'click');
      await page.evaluate(() => {
        window.layoutShifts = [];
      });
      const link = page
        .getByRole('navigation', { name: 'Admin sections' })
        .getByRole('link', { name: NAMES[path], exact: true });
      await link.click();
      const heading = page.getByRole('heading', { level: 1, name: NAMES[path], exact: true });
      await expect(heading).toBeVisible();
      await expect(page.locator('[data-outline]')).toHaveCount(0);
      const opening = page.locator('.admin-canvas [role=status] + [aria-hidden]');
      await expect(opening).toHaveClass(/ui-enter/);
      await expect(opening).toHaveCSS('opacity', '1');

      await watchOutlines(page);
      await step(page, 'payload');
      release();
      const own = page.locator('[data-outline]');
      await expect(own).toBeVisible();
      await expect(opening.and(page.locator(':not([data-outline])'))).toHaveCount(0);
      await step(page, 'page');
      const frames = await page.evaluate(() => window.outlineFrames);
      // One outline in every frame, and as opaque as the last: no gap, no second fade, never both.
      expect(frames.filter((drawn) => drawn.length !== 1 || drawn[0]!.opacity !== 1)).toEqual([]);
      expect(new Set(frames.map(([drawn]) => drawn!.name)).size).toBe(2);
      // The router offers the focus to each page it opens, and a page that can scroll takes it.
      await expect(link).toBeFocused();

      for (const read of readsOf(path)) await reads.answer(read);
      await expect(own).toHaveCount(0);
      await expect(link).toBeFocused();
      await step(page, 'end');
      await expectSteady(page);
    });
});

test('the bar that reviews an edited setting sticks above the notices', async ({ page }) => {
  await page.setViewportSize(PHONE);
  const replies = { queue: ALARM, settings: settings(true) };
  await openInTurn(page, '/admin/settings', readsOf('/admin/settings'), 'few', replies);
  await page.getByRole('tabpanel').getByRole('button', { name: /^Edit/ }).first().click();
  const field = page.getByRole('tabpanel').getByRole('textbox').first();
  await field.fill('changed');
  // The focus may bring the field only just into view. The bar does not rise above its group, which
  // then has too little room over the notices.
  await field.evaluate((input) => input.scrollIntoView({ block: 'center' }));
  const review = page.getByRole('button', { name: /^Review .* changes$/ });
  await expect(review).toBeInViewport({ ratio: 1 });
  const bar = (await review.locator('xpath=..').boundingBox())!;
  const notice = (await turnsNotStarting(page).boundingBox())!;
  expect(bar.y + bar.height).toBeLessThanOrEqual(notice.y);
});

test('a control that takes the focus is scrolled out from under the notices', async ({ page }) => {
  await page.setViewportSize(PHONE);
  const replies = { queue: ALARM, settings: settings(true) };
  await openInTurn(page, '/admin/users', readsOf('/admin/users'), 'many', replies);
  await page.getByRole('combobox', { name: 'Account state' }).focus();
  const covered: string[] = [];
  for (let press = 0; press < 40; press += 1) {
    await page.keyboard.press('Tab');
    const under = await page.evaluate(() => {
      const control = document.activeElement!;
      const { x, y, width, height } = control.getBoundingClientRect();
      const top = document.elementFromPoint(x + width / 2, y + height / 2);
      return top?.closest('[role=alert], [role=status]') ? control.outerHTML.slice(0, 120) : null;
    });
    if (under) covered.push(under);
  }
  expect(covered).toEqual([]);
  // It went far enough for the page to scroll.
  expect(
    await page.locator('#agents-workspace').evaluate((main) => main.scrollTop),
  ).toBeGreaterThan(0);
});

test('the end of a page is clear of the notices once it is scrolled to', async ({ page }) => {
  await page.setViewportSize(PHONE);
  const replies = { queue: ALARM, settings: settings(true) };
  await openInTurn(page, '/admin/users', readsOf('/admin/users'), 'many', replies);
  const last = page.getByRole('button', { name: 'Next', exact: true });
  const scrolled = await page.locator('#agents-workspace').evaluate((main) => {
    main.scrollTo(0, main.scrollHeight);
    return main.scrollTop;
  });
  expect(scrolled).toBeGreaterThan(0);
  const button = (await last.boundingBox())!;
  const notice = (await turnsNotStarting(page).boundingBox())!;
  expect(button.y + button.height).toBeLessThanOrEqual(notice.y);
});
