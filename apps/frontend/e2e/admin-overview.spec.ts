import { type Page } from '@playwright/test';
import { overviewAnswers, overviewUser, routeOverview } from './adminOverviewFixtures';
import { step, watchShifts } from './adminPages';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';

const CHECKS = '/admin/agent/overview/security-checks';

const USAGE = '/admin/agent/usage';

const OVERVIEW = '/admin/agent/overview';

const LOWER = ['Turns per day', 'Most active users', 'Leases ending first', 'Recent changes'];
const part = (page: Page, name: string) => page.getByRole('region', { name });

async function boxes(page: Page, names: string[]) {
  const found = [];
  for (const name of names) {
    await expect(part(page, name)).toBeVisible();
    found.push((await part(page, name).boundingBox())!);
  }
  return found;
}

/** Keeps an answer back until the function it returns is called. */
async function hold(page: Page, url: string, json: unknown) {
  let answer = () => {};
  const held = new Promise<void>((resolve) => (answer = resolve));
  await page.route(url, async (route) => {
    await held;
    return route.fulfill({ json });
  });
  return () => answer();
}

const holdUsage = (page: Page, json: unknown) => hold(page, '**/api/admin/agent/usage?*', json);

/** A week in which two people used the service. */
function weekOfTwo() {
  const usage = overviewAnswers()[USAGE];
  const groups = usage.by_user.groups.slice(0, 2);
  return { ...usage, by_user: { group_count: 2, groups, other: null } };
}

/** How far anything on the page is wider than its place. */
async function spill(page: Page) {
  return page.evaluate(() =>
    Math.max(
      ...[...document.querySelectorAll('section[aria-labelledby]')].map(
        (section) => section.scrollWidth - section.clientWidth,
      ),
      document.scrollingElement!.scrollWidth - document.scrollingElement!.clientWidth,
    ),
  );
}

/** How far each day's name is from the next one's, at the least. */
async function betweenDays(page: Page) {
  const days = part(page, 'Turns per day').getByRole('listitem').getByRole('link');
  await expect(days).toHaveCount(8);
  const words = await days.evaluateAll((links) =>
    links.map((link) => {
      const range = document.createRange();
      range.selectNodeContents(link.lastElementChild!);
      const { left, right } = range.getBoundingClientRect();
      return { left, right };
    }),
  );
  return Math.min(...words.slice(1).map(({ left }, index) => left - words[index].right));
}

test.beforeEach(({ page }) => routeOverview(page));
test.afterEach(noUnknownCalls);

test.describe('beside the task list at 1,100px', () => {
  test.use({ viewport: { width: 1100, height: 760 } });

  test("the account menu's Admin item opens the Overview", async ({ page }) => {
    await page.goto('/admin/usage');
    await page.getByRole('button', { name: /^Account menu/ }).click();
    await page
      .getByRole('menu', { name: 'Account menu' })
      .getByRole('menuitem', { name: 'Admin', exact: true })
      .click();
    await expect(page).toHaveURL(/\/admin$/);
    await expect(page).toHaveTitle(/^Overview · Admin/);
    const sections = page.getByRole('navigation', { name: 'Admin sections' });
    await expect(sections.getByRole('link', { name: 'Overview' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(await sections.evaluate((strip) => strip.scrollWidth - strip.clientWidth)).toBe(0);
  });

  test('each thing that needs attention is on one line, with a button that leads to it', async ({
    page,
  }) => {
    await page.goto('/admin');
    const lines = part(page, 'Needs attention').getByRole('listitem');
    await expect(lines).toHaveText([
      '3 people are waiting for approvalCleo Ferris, Dana Wick, Eli Thorne · the first has waited 3 daysReview',
      'Server maple is offlineNo answer for 42 minutesOpen',
      '4 turns failed in the last 24 hours2 of them on mapleOpen',
      'Lease of elm ends in 2 daysRenewal was refusedOpen',
      'No alert webhookSet up',
    ]);
    const heights = await lines.evaluateAll((rows) => rows.map((row) => row.clientHeight));
    expect(new Set(heights).size).toBe(1);
    // The browser is in UTC here, which is said once.
    const at = /\d+ [A-Z][a-z]{2} \d{4}, \d\d:\d\d/.source;
    await expect(lines.nth(0).getByRole('link')).toHaveAccessibleDescription(
      new RegExp(`^The first applied ${at}:\\d\\d UTC$`),
    );
    await expect(lines.nth(2).getByRole('link')).toHaveAccessibleDescription(
      new RegExp(`^Turns created from ${at}:\\d\\d UTC to ${at}:\\d\\d UTC$`),
    );
    await lines.nth(1).getByRole('link').click();
    await expect(page).toHaveURL(/\/admin\/servers\/alloc-maple$/);
    // The address alone is right on a page that could not be displayed too.
    await expect(page.getByRole('heading', { level: 1, name: 'maple' })).toBeVisible();
  });

  test('one line for several servers names their states, and its button says them all', async ({
    page,
  }) => {
    const servers = overviewAnswers()['/admin/agent/servers'];
    const failed = { ...servers, active_host: null, hosts: [] };
    failed.allocations = servers.allocations.map((one) => ({ ...one, state: 'failed' }));
    await routeOverview(page, { '/admin/agent/servers': failed });
    for (const width of [1100, 390]) {
      await page.setViewportSize({ width, height: 844 });
      await page.goto('/admin');
      const line = part(page, 'Needs attention')
        .getByRole('listitem')
        .filter({ hasText: 'are not fully online' });
      await expect(line).toContainText(
        /\w+ \(failed\), \w+ \(failed\), \w+ \(failed\) and \d more/,
      );
      expect(await spill(page)).toBe(0);
      const button = line.getByRole('link');
      await button.focus();
      await page.keyboard.press('Shift+Tab');
      await page.keyboard.press('Tab');
      await expect(button).toBeFocused();
      const tip = page.getByRole('tooltip');
      await expect(tip).toHaveText(/^\w+: failed(\n\w+: failed){3,}$/, { useInnerText: true });
      const box = (await tip.boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(width);
      await page.keyboard.press('Escape');
      await expect(tip).toBeHidden();
    }
  });

  test('the lower parts sit two to a row, and both columns start at the same places', async ({
    page,
  }) => {
    await page.goto('/admin');
    const [turns, users, leases, changes] = await boxes(page, LOWER);
    expect(users.y).toBe(turns.y);
    expect(changes.y).toBe(leases.y);
    expect(leases.y).toBeGreaterThan(turns.y + turns.height);
    expect(leases.x).toBe(turns.x);
    expect(changes.x).toBe(users.x);
    expect(users.width).toBe(turns.width);
    expect(await spill(page)).toBe(0);
  });

  test('the leases share one axis, and pressing anywhere on a row opens the lease', async ({
    page,
  }) => {
    await page.goto('/admin');
    const leases = part(page, 'Leases ending first');
    const rows = leases.getByRole('listitem');
    await expect(rows).toHaveText([
      'elm2 days leftRenewal refused',
      'maple5 days leftRenews itself',
      'hazel6 days leftRenews itself',
      'birch11 days leftRenews itself',
      'cedar16 days leftRenews itself',
    ]);
    const bars = await leases.locator('[data-lease-bar]').evaluateAll((marks) =>
      marks.map((mark) => {
        const { left, width } = mark.getBoundingClientRect();
        return { left, width };
      }),
    );
    expect(new Set(bars.map(({ left }) => left)).size).toBe(1);
    expect(bars.map(({ width }) => width)).toEqual(
      bars.map(({ width }) => width).sort((one, two) => one - two),
    );
    await rows.nth(3).click();
    await expect(page).toHaveURL(/\/admin\/servers\/alloc-birch\/lease$/);
  });

  test('a server named as real ones are has its whole name beside its lease', async ({ page }) => {
    const answers = overviewAnswers()['/admin/agent/servers'];
    await routeOverview(page, {
      '/admin/agent/servers': {
        ...answers,
        allocations: answers.allocations.map((item) => ({ ...item, name: `lab-${item.name}-02` })),
      },
    });
    for (const width of [1440, 1100, 390]) {
      await page.setViewportSize({ width, height: 900 });
      await page.goto('/admin');
      const leases = part(page, 'Leases ending first');
      const names = leases.getByRole('listitem').getByRole('link');
      await expect(names).toHaveCount(5);
      const cut = await names.evaluateAll((links) =>
        links.filter((link) => link.scrollWidth > link.clientWidth).map((link) => link.textContent),
      );
      expect(cut, `at ${width}px`).toEqual([]);
      const bars = await leases
        .locator('[data-lease-bar]')
        .evaluateAll((marks) => marks.map((mark) => mark.getBoundingClientRect().left));
      expect(new Set(bars).size).toBe(1);
      expect(await spill(page)).toBe(0);
    }
  });

  test('the headline figures fill two rows of three, each row in line with the page', async ({
    page,
  }) => {
    await page.goto('/admin');
    await expect(page.getByRole('link', { name: 'Servers online 4 of 6' })).toBeVisible();
    const left = (await page.getByRole('heading', { level: 1 }).boundingBox())!.x;
    const labels = await page.locator('dl[aria-label="Headline figures"] dt').evaluateAll((terms) =>
      terms.map((term) => ({
        x: term.getBoundingClientRect().x,
        y: term.getBoundingClientRect().y,
      })),
    );
    expect(labels).toHaveLength(6);
    const rows = [labels.slice(0, 3), labels.slice(3)];
    for (const row of rows) {
      expect(new Set(row.map(({ y }) => y)).size).toBe(1);
      expect(row[0].x).toBeCloseTo(left, 1);
    }
    expect(rows[1][0].y).toBeGreaterThan(rows[0][0].y);
  });

  test('a figure is a link wherever it is pressed: its label, its number and its note', async ({
    page,
  }) => {
    for (const words of ['Sandboxes', 'idle']) {
      await page.goto('/admin');
      const strip = page.locator('dl[aria-label="Headline figures"]');
      const place = (await strip.getByText(words).boundingBox())!;
      await page.mouse.click(place.x + 4, place.y + place.height / 2);
      await expect(page).toHaveURL(/\/admin\/sandboxes$/);
    }
  });

  test('the running turns open as a list of just those', async ({ page }) => {
    await page.goto('/admin');
    const asked = page.waitForRequest('**/api/admin/agent/runs?*');
    await page.getByRole('link', { name: 'Turns running 14 of 68' }).click();
    expect(new URL((await asked).url()).searchParams.get('state')).toBe('running');
    await expect(page.getByRole('button', { name: 'Turns', pressed: true })).toBeVisible();
    await expect(page.getByText('This link')).toHaveCount(0);
  });

  for (const [place, width] of [
    ['two abreast', 1100],
    ['one under another', 390],
  ] as const)
    test(`a week without a turn leaves no room for one, ${place}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 760 });
      await page.emulateMedia({ reducedMotion: 'reduce' });
      const usage = overviewAnswers()[USAGE];
      const answer = await holdUsage(page, {
        ...usage,
        summary: { ...usage.summary, run_count: 0 },
        by_user: { group_count: 0, groups: [], other: null },
      });
      await page.goto('/admin');
      await expect(part(page, 'Recent changes').getByRole('listitem')).toHaveCount(6);
      const [, waiting] = await boxes(page, LOWER);
      answer();
      await expect(page.getByText('No turns in the last 7 days')).toHaveCount(2);
      const [turns, users] = await boxes(page, LOWER);
      expect(waiting.height).toBeGreaterThan(200);
      expect(users.height).toBe(turns.height);
      expect(users.height).toBeLessThan(100);
    });

  test('a service without turns has parts as short while its week is read again', async ({
    page,
  }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    const usage = overviewAnswers()[USAGE];
    // The totals of no turns, as the server sends them.
    const summary = { ...usage.summary, run_count: 0, totals: null };
    const answer = await holdUsage(page, {
      ...usage,
      summary,
      by_user: { group_count: 0, groups: [], other: null },
    });
    await page.goto('/admin');
    answer();
    await expect(page.getByText('No turns in the last 7 days')).toHaveCount(2);
    await expect(page.getByRole('link', { name: 'Tokens 0' })).toBeVisible();

    const again = await holdUsage(page, { ...usage, summary });
    await page.reload();
    await expect(part(page, 'Recent changes').getByRole('listitem')).toHaveCount(6);
    const before = await boxes(page, LOWER);
    await expect(page.getByText('No turns in the last 7 days')).toHaveCount(0);
    again();
    await expect(page.getByText('No turns in the last 7 days')).toHaveCount(2);
    expect(await boxes(page, LOWER)).toEqual(before);
  });

  test('what stands beside Refresh has its place before the page was read', async ({ page }) => {
    const answer = await hold(page, `**/api${OVERVIEW}`, overviewAnswers()[OVERVIEW]);
    await page.goto('/admin');
    const actions = page.getByRole('button', { name: 'Refresh' }).locator('..');
    const before = await actions.boundingBox();
    answer();
    await expect(page.getByText('Updated just now')).toBeVisible();
    expect(await actions.boundingBox()).toEqual(before);
  });

  test('no change moves as the name of who made it arrives', async ({ page }) => {
    // Where a long name leaves the words beside it the least room.
    await page.setViewportSize({ width: 390, height: 760 });
    const accounts = [0, 1].map((index) => {
      const user = overviewUser(index);
      const user_name = 'Ada Augusta Marsh of the Imaging Laboratory';
      return { ...user, identity: { ...user.identity, user_name } };
    });
    const answer = await hold(page, '**/api/v1/admin/accounts/lookup*', { accounts });
    await page.goto('/admin');
    const changes = part(page, 'Recent changes');
    await expect(changes.getByRole('listitem')).toHaveCount(6);
    const places = () =>
      changes.locator('li, li > *').evaluateAll((all) =>
        all.map((element) => {
          const { x, y, width, height } = element.getBoundingClientRect();
          return [x, y, width, height].map(Math.round);
        }),
      );
    const before = await places();
    answer();
    await expect(changes).toContainText('Ada Augusta Marsh');
    expect(await places()).toEqual(before);
  });

  test('a bar is as tall as its day had turns, and opens them', async ({ page }) => {
    await page.goto('/admin');
    const days = part(page, 'Turns per day').getByRole('listitem').getByRole('link');
    expect(await betweenDays(page)).toBeGreaterThan(6);
    const bars = await days.evaluateAll((links) =>
      links.map((link) => link.children[1].getBoundingClientRect().height),
    );
    expect(Math.max(...bars)).toBe(bars[6]);
    // 84 px stand for 88 turns where 168 have twice that.
    expect(bars[1] / bars[6]).toBeCloseTo(88 / 168, 1);
    await days.nth(6).click();
    await expect(page).toHaveURL(/\/admin\/activity\?level=turns&since=.*T00%3A00%3A00.*&until=/);
    await expect(page.getByRole('button', { name: 'Turns', pressed: true })).toBeVisible();
  });

  test("the week's usage holds up nothing else and moves nothing", async ({ page }) => {
    // The page would be measured as it comes in.
    await page.emulateMedia({ reducedMotion: 'reduce' });
    const answer = await holdUsage(page, overviewAnswers()[USAGE]);
    await page.goto('/admin');
    await expect(page.getByRole('link', { name: 'Turns running 14 of 68' })).toBeVisible();
    await expect(part(page, 'Recent changes').getByRole('listitem')).toHaveCount(6);
    const before = await boxes(page, LOWER);
    await expect(part(page, 'Most active users').getByRole('listitem')).toHaveCount(0);
    answer();
    await expect(part(page, 'Most active users').getByRole('listitem')).toHaveCount(5);
    expect(await boxes(page, LOWER)).toEqual(before);
    await expect(
      part(page, 'Most active users').getByRole('link', { name: 'Ada Marsh' }),
    ).toHaveAttribute('href', `/admin/users/${overviewUser(0).id}`);
  });

  for (const width of [390, 1440])
    test(`a list of two users is two rows tall, whenever it comes, at ${width}px`, async ({
      page,
    }) => {
      // So tall that a move of any part is recorded.
      await page.setViewportSize({ width, height: 2400 });
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await watchShifts(page);
      const users = part(page, 'Most active users').getByRole('listitem');
      const changes = part(page, 'Recent changes').getByRole('listitem');

      // After the page was drawn.
      const answerUsage = await holdUsage(page, weekOfTwo());
      await page.goto('/admin');
      await expect(changes).toHaveCount(6);
      const waiting = await boxes(page, LOWER);
      await step(page, 'usage');
      answerUsage();
      await expect(users).toHaveCount(2);
      const after = await boxes(page, LOWER);
      const list = (await part(page, 'Most active users').getByRole('list').boundingBox())!;
      const last = (await users.last().boundingBox())!;
      expect(list.y + list.height).toBe(last.y + last.height);
      // What stands under the list has come up at once, and nothing else has moved.
      expect(after.slice(0, 2).map(({ x, y }) => [x, y])).toEqual(
        waiting.slice(0, 2).map(({ x, y }) => [x, y]),
      );
      await step(page, 'end');
      const shifts = await page.evaluate(() => window.layoutShifts);
      expect(
        shifts.filter(({ after: happened }) => happened === 'usage').length,
        JSON.stringify(shifts, null, 1),
      ).toBe(width === 390 ? 1 : 0);

      // On the next visit its outline is as tall.
      const answerAgain = await holdUsage(page, weekOfTwo());
      await page.reload();
      await expect(changes).toHaveCount(6);
      expect(await boxes(page, LOWER)).toEqual(after);
      answerAgain();
      await expect(users).toHaveCount(2);
      expect(await boxes(page, LOWER)).toEqual(after);

      // Before the page is drawn, which waits for the applications.
      const answerRest = await hold(page, `**/api${OVERVIEW}`, overviewAnswers()[OVERVIEW]);
      const read = page.waitForResponse('**/api/admin/agent/usage?*');
      await page.evaluate(() => localStorage.clear());
      await page.reload();
      await (await read).finished();
      answerRest();
      await expect(changes).toHaveCount(6);
      await expect(users).toHaveCount(2);
      expect(await boxes(page, LOWER)).toEqual(after);
    });

  test('a failed captcha check opens the empty field, focused', async ({ page }) => {
    const checks = overviewAnswers()[CHECKS];
    await routeOverview(page, {
      [CHECKS]: {
        ...checks,
        checks: checks.checks.map((check) =>
          check.id === 'captcha'
            ? { ...check, status: 'failed', configured: false, site_key_set: false }
            : check,
        ),
      },
    });
    await new SettingsServer().route(page);
    await page.goto('/admin');
    await part(page, 'Needs attention')
      .getByRole('link', { name: 'Set up: Security check failed: Captcha' })
      .click();
    const field = 'accounts.turnstile_secret_key';
    await expect(page).toHaveURL(
      (url) => url.pathname === '/admin/settings/sign-in' && url.hash === `#${field}`,
    );
    await expect(page.locator(`[id="setting-${field}"]`)).toBeFocused();
  });
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 404, height: 760 }, isMobile: true, hasTouch: true });

  test('the parts are one to a row, none spilling sideways, and Refresh stays by the title', async ({
    page,
  }) => {
    await page.goto('/admin');
    const found = await boxes(page, ['Needs attention', ...LOWER]);
    for (const [index, box] of found.entries()) {
      expect(box.x).toBe(found[0].x);
      if (index > 0) expect(box.y).toBeGreaterThan(found[index - 1].y);
    }
    expect(await spill(page)).toBe(0);
    expect(await betweenDays(page)).toBeGreaterThan(6);
    const buttons = part(page, 'Needs attention').getByRole('link');
    await expect(buttons).toHaveCount(5);
    await expect(part(page, 'Needs attention').getByText('the first has waited')).toBeInViewport();
    for (const button of await buttons.all())
      expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    const title = (await page.getByRole('heading', { level: 1 }).boundingBox())!;
    const refresh = (await page.getByRole('button', { name: 'Refresh' }).boundingBox())!;
    expect(refresh.y).toBeLessThan(title.y + title.height);
    expect(refresh.x).toBeGreaterThan(title.x + title.width);
  });
});
