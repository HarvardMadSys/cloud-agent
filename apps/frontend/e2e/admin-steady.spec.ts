import type { Page, Route } from '@playwright/test';
import { autoscalingPool } from '../src/test/autoscaling';
import { connectionFields } from '../src/test/compute';
import { configurationOf } from '../src/test/settings';
import { holdParts } from './buildParts';
import {
  answerTo,
  expectStill,
  heldAdministrator,
  PAGES,
  readsOf,
  needingSetup,
  step,
  watchShifts,
  withoutLongTimers,
  type AdminPath,
  type Read,
  type Size,
} from './adminPages';
import { settled } from './motion';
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
 * Opens the page with every read held, then answers them one at a time in the order given. `last`
 * lets come what the page waits for besides these.
 */
async function openInTurn(
  page: Page,
  address: string,
  order: Read[],
  size: Size,
  replies: Partial<Record<Read, unknown>> = {},
  last = async () => {},
) {
  const reads = await heldAdministrator(page, size, replies);
  await withoutLongTimers(page);
  await watchShifts(page);
  await page.goto(address);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  // The outline is on screen before anything answers, so what replaces it can move it.
  await expect(page.locator('[data-outline]').first()).toBeVisible();
  for (const read of order) {
    await step(page, read);
    await reads.answer(read);
  }
  await last();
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
  await expectStill(page);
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
        const order = [...PAGES[path], 'configuration', 'queue'] as Read[];
        const replies = { queue: ALARM, configuration: needingSetup() };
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

    for (const subject of ['sandboxes', 'security'])
      test(`the ${subject} settings stay where they are as each read answers`, async ({ page }) => {
        const order = readsOf('/admin/settings/general').reverse();
        await openInTurn(page, `/admin/settings/${subject}`, order, 'few');
        await expectSteady(page);
      });

    for (const [subject, shown] of [
      ['servers', 'New servers'],
      ['auto-scaling', 'Pool'],
    ] as const)
      test(`the ${subject} settings stay where they are as their code comes last`, async ({
        page,
      }) => {
        const parts = await holdParts(page, ['ComputeGroups']);
        const address = `/admin/settings/${subject}` as const;
        const group = page.getByRole('heading', { name: shown, exact: true });
        await openInTurn(page, address, readsOf(address), 'few', {}, async () => {
          await expect(group).toHaveCount(0);
          parts.release();
        });
        await expect(group).toBeVisible();
        await expectSteady(page);
      });

    test('the servers settings stay where they are when their rows say what to do first', async ({
      page,
    }) => {
      const account = { ...connectionFields, provider_id: 'cloudlab', configuration: {} };
      const connections = [
        { ...account, id: 'new', name: 'Example CloudLab', status: 'verified' },
        { ...account, id: 'old', name: 'Example CloudLab, old address', status: 'needs_token' },
      ];
      const status = { ...(answerTo('setupStatus', 'few') as object), values_changed: true };
      const address = '/admin/settings/servers';
      await openInTurn(page, address, readsOf(address), 'few', {
        connections: { connections },
        setupStatus: status,
      });
      const rows = page.getByRole('region', { name: 'New servers' });
      await expect(rows.getByText('old address needs its token again.')).toBeVisible();
      await expect(rows.getByRole('button', { name: 'Prepare' })).toBeVisible();
      await expectSteady(page);
    });

    for (const last of ['autoScaling', 'connections'] as const)
      test(`the auto-scaling settings stay where they are when it has stopped, ${last} last`, async ({
        page,
      }) => {
        const account = { ...connectionFields, provider_id: 'cloudlab', configuration: {} };
        const connections = [{ ...account, id: 'lab', name: 'Example', status: 'needs_token' }];
        const address = '/admin/settings/auto-scaling';
        const order = readsOf(address).filter((read) => read !== last);
        await openInTurn(page, address, [...order, last], 'few', {
          autoScaling: autoscalingPool({}, { blocker_code: 'autoscaling_acquire_blocked' }),
          configuration: configurationOf({ 'autoscaling/connection_id': { value: 'lab' } }),
          connections: { connections },
        });
        await expect(page.getByRole('status').filter({ hasText: 'Stopped' })).toBeVisible();
        await expect(page.getByText('Enter the token of Example again.')).toBeVisible();
        expect(await page.evaluate(() => window.layoutShifts)).toEqual([]);
      });

    test('the listed sign-up domains arrive without moving what is around them', async ({
      page,
    }) => {
      const listed = Array.from({ length: 30 }, (_, at) => `department-${at}.example.edu`);
      const configuration = configurationOf({
        'application/accounts.approval_policy': { value: 'domains' },
        'application/accounts.signup_domains': { value: listed.join(', ') },
      });
      const order = readsOf('/admin/settings/general').reverse();
      await openInTurn(page, '/admin/settings/sign-in', order, 'few', { configuration });
      await expect(page.getByText('department-29.example.edu')).toBeAttached();
      expect(await page.evaluate(() => window.layoutShifts)).toEqual([]);
    });
  });
}

test('settings whose code cannot be read say so, and are there after Retry', async ({ page }) => {
  const parts = await holdParts(page, ['ComputeGroups']);
  parts.refuse(true);
  await openInTurn(page, '/admin/settings/servers', readsOf('/admin/settings/servers'), 'few');
  const alert = page.getByRole('alert').filter({ hasText: 'could not be loaded' });
  await expect(alert).toBeVisible();
  parts.refuse(false);
  parts.release();
  await page.getByRole('button', { name: 'Retry' }).click();
  await expect(page.getByRole('heading', { name: 'New servers' })).toBeVisible();
  await expect(alert).toHaveCount(0);
});

test('auto-scaling found by a search says what it needs before the code of its groups is there', async ({
  page,
}) => {
  await holdParts(page, ['ComputeGroups']);
  await openInTurn(page, '/admin/settings/general', readsOf('/admin/settings/general'), 'few');
  await page.getByRole('searchbox', { name: 'Find a setting' }).fill('autoscaling.enabled');
  const row = page.locator('[data-setting="autoscaling//enabled"]');
  const missing = 'Server setups: Up to 1 server needs 1 setup, and the list has none.';
  await expect(row).toContainText(missing);
  await row.getByRole('switch').click();
  await expect(row.getByRole('switch')).toBeChecked();
  await expect(row).toContainText(missing);
  await page.getByRole('button', { name: 'Review', exact: true }).click();
  const review = page.getByRole('dialog', { name: 'Review 1 change' });
  await expect(review).toContainText(missing);
  await expect(review.getByRole('button', { name: 'Save' })).toBeDisabled();
});

const usersViews = (page: Page) => page.getByRole('group', { name: 'Show' });

/** Where each view of the list starts, and the room between its last word and the next one's. */
const placesOf = (page: Page) =>
  usersViews(page).evaluate((group) => {
    const words = [...group.querySelectorAll('button')].map((view) => {
      const range = document.createRange();
      range.selectNodeContents(view);
      return range.getBoundingClientRect();
    });
    return {
      starts: words.map(({ left }) => left),
      gaps: words.slice(1).map(({ left }, at) => left - words[at].right),
    };
  });

test('the first counts of many accounts move each view by a digit or two, and leave no gap', async ({
  page,
}) => {
  await page.setViewportSize(DESKTOP);
  const reads = await heldAdministrator(page, 'many');
  await page.goto('/admin/users');
  await expect(usersViews(page).getByRole('button', { name: /^Closed/ })).toBeVisible();
  const before = await placesOf(page);
  await reads.answer('accounts');
  await expect(usersViews(page).getByRole('button', { name: 'All 132' })).toBeVisible();
  const after = await placesOf(page);
  after.starts.forEach((start, at) =>
    expect(Math.abs(start - before.starts[at])).toBeLessThanOrEqual(16),
  );
  expect(Math.max(...after.gaps) - Math.min(...after.gaps)).toBeLessThan(1);
});

test('counts read before move no view while they are read again', async ({ page }) => {
  await page.setViewportSize(DESKTOP);
  const reads = await heldAdministrator(page, 'many');
  await page.goto('/admin/users');
  await reads.answer('accounts');
  const all = usersViews(page).getByRole('button', { name: 'All 132' });
  await expect(all).toBeVisible();
  const places = await placesOf(page);
  await page.getByRole('link', { name: 'Announcements' }).click();
  await expect(all).toHaveCount(0);
  let answer = () => {};
  const held = new Promise<void>((resolve) => (answer = resolve));
  await page.route('**/api/v1/admin/accounts?*', async (route) => {
    await held;
    await route.fallback();
  });
  const again = page.waitForResponse('**/api/v1/admin/accounts?*');
  await page.getByRole('link', { name: 'People' }).click();
  await expect(all).toBeVisible();
  expect(await placesOf(page)).toEqual(places);
  answer();
  await again;
  await expect(page.getByRole('button', { name: 'Refresh' })).toBeEnabled();
  expect(await placesOf(page)).toEqual(places);
});

test('counts that this browser has shown before have their room when the page is opened again', async ({
  page,
}) => {
  await page.setViewportSize(DESKTOP);
  const reads = await heldAdministrator(page, 'many');
  await page.goto('/admin/users');
  await reads.answer('accounts');
  const all = usersViews(page).getByRole('button', { name: 'All 132' });
  await expect(all).toBeVisible();
  let answer = () => {};
  const held = new Promise<void>((resolve) => (answer = resolve));
  await page.route('**/api/v1/admin/accounts?*', async (route) => {
    await held;
    await route.fallback();
  });
  await page.reload();
  await expect(usersViews(page).getByRole('button', { name: /^Closed/ })).toBeVisible();
  await expect(all).toHaveCount(0);
  const starts = () =>
    usersViews(page)
      .getByRole('button')
      .evaluateAll((views) => views.map((view) => view.getBoundingClientRect().left));
  const before = await starts();
  answer();
  await expect(all).toBeVisible();
  // Half a pixel is what the heavier digits of those who wait add.
  (await starts()).forEach((start, at) =>
    expect(Math.abs(start - before[at])).toBeLessThanOrEqual(0.5),
  );
});

for (const [name, viewport] of [
  ['desktop', DESKTOP],
  ['400 px', PHONE],
] as const)
  test(`the account that a link holds the log to is named in place, ${name}`, async ({ page }) => {
    await page.setViewportSize(viewport);
    const id = '01JF8Z6Q3V0R5K7N2M4P6T8W9Y';
    const log = answerTo('audit', 'many') as { entries: object[] };
    const about = { target_user_id: id, subject_label: 'visiting.researcher@lab.example.edu' };
    const entries = log.entries.map((entry) => ({ ...entry, ...about }));
    const reads = await heldAdministrator(page, 'many', { audit: { ...log, entries } });
    await page.goto(`/admin/audit?user=${id}`);
    const label = page.getByText('Only about');
    await expect(label).toBeVisible();
    const before = (await label.boundingBox())!;
    expect(before.height).toBeLessThan(20);
    const remove = page.getByRole('button', { name: 'Remove the filter Only about' });
    await expect(remove).toHaveCount(0);
    await reads.answer('audit');
    await expect(remove).toBeVisible();
    await expect(label.locator('..')).toContainText('visiting.researcher@lab.example.edu');
    expect(await label.boundingBox()).toEqual(before);
  });

test.describe('a list that is read again', () => {
  test.use({ viewport: DESKTOP });

  test('reading more users keeps the rows, and the button in place', async ({ page }) => {
    await openInTurn(page, '/admin/users', readsOf('/admin/users'), 'many');
    const more = page.getByRole('button', { name: 'Show more accounts' });
    await more.scrollIntoViewIfNeeded();
    const { x, y } = (await more.boundingBox())!;
    await page.route('**/api/v1/admin/accounts?*', () => {});
    await more.click();
    const loading = page.getByRole('button', { name: 'Loading accounts…' });
    await expect(loading).toBeVisible();
    expect(await loading.boundingBox()).toMatchObject({ x, y });
    await expect(page.getByRole('table', { name: 'People' }).locator('tbody tr')).toHaveCount(50);
  });

  test('a refresh of the sandboxes says so without pushing the table', async ({ page }) => {
    await openInTurn(page, '/admin/sandboxes', readsOf('/admin/sandboxes'), 'few');
    const table = page.getByRole('table', { name: 'Sandboxes' });
    const before = await table.boundingBox();
    await page.route('**/api/admin/agent/sandboxes?*', () => {});
    const refresh = page.getByRole('button', { name: 'Refresh', exact: true });
    await refresh.click();
    await expect(refresh).toHaveAttribute('aria-disabled', 'true');
    expect(await table.boundingBox()).toEqual(before);
  });
});

test('notices known from one page are at the foot of the next as it opens', async ({ page }) => {
  await page.setViewportSize(DESKTOP);
  const replies = { queue: ALARM, configuration: needingSetup() };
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

/** What each page is called in the console's own links. A server's page is opened from the list. */
const NAMES = {
  '/admin': 'Overview',
  '/admin/users': 'Users',
  '/admin/servers': 'Servers',
  '/admin/sandboxes': 'Sandboxes',
  '/admin/agents': 'Agents',
  '/admin/models': 'Models',
  '/admin/security': 'Security',
  '/admin/database': 'Database',
} satisfies Partial<Record<AdminPath, string>>;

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

  for (const path of Object.keys(NAMES) as (keyof typeof NAMES)[])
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

test('the bar of unsaved settings stands above the notices', async ({ page }) => {
  await page.setViewportSize(PHONE);
  const replies = { queue: ALARM, configuration: needingSetup() };
  const address = '/admin/settings/general';
  await openInTurn(page, address, readsOf(address), 'few', replies);
  await page.locator('[data-setting]').getByRole('textbox').first().fill('changed');
  const bar = page.getByRole('region', { name: 'Unsaved changes' });
  await settled(bar);
  await expect(bar.getByRole('button', { name: 'Review' })).toBeInViewport({ ratio: 1 });
  const { y, height } = (await bar.boundingBox())!;
  const notice = (await turnsNotStarting(page).boundingBox())!;
  expect(y + height).toBeLessThanOrEqual(notice.y);
  // Nothing on the page moves for it.
  await expectSteady(page);
});

test('a control that takes the focus is scrolled out from under the notices', async ({ page }) => {
  await page.setViewportSize(PHONE);
  const replies = { queue: ALARM, configuration: needingSetup() };
  await openInTurn(page, '/admin/users', readsOf('/admin/users'), 'many', replies);
  await page.getByRole('button', { name: 'Refresh', exact: true }).focus();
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
  const replies = { queue: ALARM, configuration: needingSetup() };
  await openInTurn(page, '/admin/users', readsOf('/admin/users'), 'many', replies);
  const last = page.getByRole('button', { name: 'Show more accounts' });
  const scrolled = await page.locator('#agents-workspace').evaluate((main) => {
    main.scrollTo(0, main.scrollHeight);
    return main.scrollTop;
  });
  expect(scrolled).toBeGreaterThan(0);
  const button = (await last.boundingBox())!;
  const notice = (await turnsNotStarting(page).boundingBox())!;
  expect(button.y + button.height).toBeLessThanOrEqual(notice.y);
});
