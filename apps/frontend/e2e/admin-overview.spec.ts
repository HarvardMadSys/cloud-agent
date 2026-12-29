import { type Locator, type Page } from '@playwright/test';
import { overviewAnswers, overviewUser, routeOverview } from './adminOverviewFixtures';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

const CHECKS = '/admin/agent/overview/security-checks';

const USAGE = '/admin/agent/usage';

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

/** Keeps the week's usage back until the function it answers is called. */
async function holdUsage(page: Page, json: unknown) {
  let answer = () => {};
  const held = new Promise<void>((resolve) => (answer = resolve));
  await page.route('**/api/admin/agent/usage?*', async (route) => {
    await held;
    return route.fulfill({ json });
  });
  return () => answer();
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

/** Opens the checklist, which is folded under its count. */
async function openChecklist(page: Page): Promise<Locator> {
  const checklist = part(page, 'Security checklist');
  await checklist.locator('summary').click();
  const checks = checklist.getByRole('list', { name: 'Security checks' }).getByRole('listitem');
  await expect(checks.first()).toBeVisible();
  return checks;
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
    await lines.nth(1).getByRole('link').click();
    await expect(page).toHaveURL(/\/admin\/servers\/alloc-maple$/);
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
    await page.getByRole('link', { name: 'Turns running 14 of 60' }).click();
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
    await expect(page.getByRole('link', { name: 'Turns running 14 of 60' })).toBeVisible();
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

  test("each check's status, line and link sit on one row, on one baseline", async ({ page }) => {
    const answers = overviewAnswers()[CHECKS];
    const signup = { ...answers.checks[0], status: 'failed', approval: 'domains' };
    await routeOverview(page, {
      [CHECKS]: {
        ...answers,
        checks: [{ ...signup, provider_approves: true }, ...answers.checks.slice(1)],
      },
    });
    await page.goto('/admin');
    const checks = await openChecklist(page);
    await expect(checks).toHaveCount(6);
    for (const check of await checks.all()) {
      const [status, , line, link] = await check
        .locator(':scope > *')
        .evaluateAll((cells) => cells.map((cell) => cell.getBoundingClientRect().top));
      // Baseline-aligned in one grid row: the tops differ by a few pixels at most.
      expect(Math.abs(line - status)).toBeLessThan(6);
      expect(Math.abs(link - status)).toBeLessThan(6);
      // Every piece is 14px on a 20px line, so equal tops are equal baselines.
      const tops = await check.evaluate((element) => {
        const words = element.querySelector('[aria-hidden="true"]')!.nextSibling!;
        return [words, element.querySelector('p')!].map((node) => {
          const range = document.createRange();
          range.selectNodeContents(node);
          return range.getClientRects()[0].top;
        });
      });
      expect(Math.abs(tops[0] - tops[1])).toBeLessThan(0.5);
    }
    const [approval, provider] = await checks.first().getByRole('link').all();
    await expect(approval).toHaveText('Approval settings');
    await expect(provider).toHaveText('Provider approval setting');
    const [first, second] = [(await approval.boundingBox())!, (await provider.boundingBox())!];
    expect(second.x).toBe(first.x);
    expect(second.y).toBeGreaterThanOrEqual(first.y + first.height);
  });

  for (const { missing, field, captcha, secretSaved } of [
    {
      missing: 'the secret key',
      field: 'accounts.turnstile_secret_key',
      captcha: { status: 'failed', configured: false, site_key_set: false },
      secretSaved: false,
    },
    {
      missing: 'only the site key',
      field: 'accounts.turnstile_site_key',
      captcha: { status: 'passed', configured: true, site_key_set: false },
      secretSaved: true,
    },
  ]) {
    test(`with ${missing} empty, the captcha check opens that field, focused`, async ({ page }) => {
      const checks = overviewAnswers()[CHECKS];
      await routeOverview(page, {
        [CHECKS]: {
          ...checks,
          checks: checks.checks.map((check) =>
            check.id === 'captcha' ? { ...check, ...captcha } : check,
          ),
        },
        '/admin/agent/settings': captchaSettings(secretSaved),
      });
      await page.goto('/admin');
      if (captcha.status === 'failed') {
        await part(page, 'Needs attention')
          .getByRole('link', { name: 'Set up: Security check failed: Captcha' })
          .click();
      } else {
        await openChecklist(page);
        await page.getByRole('link', { name: 'Captcha settings' }).click();
      }
      await expect(page).toHaveURL(
        new RegExp(
          `/admin/settings\\?tab=accounts#application-setting-${field.replaceAll('.', '\\.')}$`,
        ),
      );
      await expect(page.locator(`[id="application-setting-${field}"]`)).toBeFocused();
    });
  }
});

function captchaSettings(secretSaved: boolean) {
  const field = { category: 'Accounts', kind: 'string', default: '' };
  return {
    revision: 1,
    definitions: [
      {
        ...field,
        key: 'accounts.turnstile_site_key',
        label: 'Turnstile site key',
        secret: false,
        description: 'Public; shown to the sign-up and phone-code forms.',
      },
      {
        ...field,
        key: 'accounts.turnstile_secret_key',
        label: 'Turnstile secret key',
        secret: true,
        description: 'When empty, captcha is not checked.',
      },
    ],
    values: { 'accounts.turnstile_site_key': '', 'accounts.turnstile_secret_key': null },
    secret_configured: { 'accounts.turnstile_secret_key': secretSaved },
    setup: { required: false, groups: [], bootstrap_missing: [] },
  };
}

test.describe('on a phone', () => {
  test.use({ viewport: { width: 404, height: 760 }, isMobile: true, hasTouch: true });

  test('the parts are one to a row, none spilling sideways, and Refresh stays by the title', async ({
    page,
  }) => {
    await page.goto('/admin');
    const found = await boxes(page, ['Needs attention', ...LOWER, 'Security checklist']);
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
