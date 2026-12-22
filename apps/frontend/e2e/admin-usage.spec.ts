import { readFile } from 'node:fs/promises';
import { type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';
import { asUsageAdministrator, routeAdminUsage, USAGE_USERS } from './adminUsageFixtures';

// The admin Usage page in the production build: an account's status beside
// its usage, the provided models' estimated cost, a change from a near-zero
// week, and each ranking downloaded as CSV, at the widths an administrator
// reads it.

test.beforeEach(async ({ page, request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await asUsageAdministrator(page);
});
test.afterEach(async ({ request }) => {
  const state = await (await request.get('/__fixture/state')).json();
  expect(state.unknown).toEqual([]);
});

const users = (page: Page) => page.getByRole('region', { name: 'Users' });

/** The line under a headline number: its change and its note. */
const under = (page: Page, label: string) =>
  page
    .locator('dt', { hasText: new RegExp(`^${label}$`) })
    .locator('xpath=following-sibling::dd[1]/span[2]');

/** A ranking's rows, without its heading row. */
const ranked = (ranking: Locator) => ranking.locator('tbody tr');

/** Every ranking's rows end inside its table, which does not scroll, and neither does the page. */
async function expectNoSpill(page: Page) {
  for (const region of ['Users', 'Models']) {
    const list = page.getByRole('region', { name: region });
    const box = (await list.boundingBox())!;
    for (const row of await ranked(list).all()) {
      const item = (await row.boundingBox())!;
      expect(item.x + item.width).toBeLessThanOrEqual(box.x + box.width + 0.5);
    }
    const scroller = list.locator('table').locator('xpath=..');
    expect(await scroller.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
  }
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth),
  ).toBeLessThanOrEqual(0);
}

test.describe('beside the task list at 1,100px', () => {
  test.use({ viewport: { width: 1100, height: 760 } });

  test('marks a suspended and a withdrawn account, with the cost of each', async ({ page }) => {
    await page.route('**/api/v1/admin/accounts/lookup?*', (route) =>
      route.fulfill({
        json: {
          accounts: USAGE_USERS.map((id, index) => ({
            id,
            email: `person${index}@example.test`,
            status: 'active',
            identity: {
              email: `person${index}@example.test`,
              label: `person${index}@example.test`,
            },
          })),
        },
      }),
    );
    await page.goto('/admin/usage');
    const rows = ranked(users(page));
    await expect(rows.nth(1).getByText('Suspended', { exact: true })).toBeVisible();
    await expect(rows.nth(2).getByText('Access withdrawn', { exact: true })).toBeVisible();
    await expect(rows.nth(0).getByText(/^(Suspended|Access withdrawn)$/)).toHaveCount(0);
    await expect(users(page).getByText('Est. cost', { exact: true })).toBeVisible();
    await expect(rows.nth(0)).toContainText('$21.4000');
    await expect(rows.nth(3)).toContainText('Other · 21 users');
    await expectNoSpill(page);

    // The name links to the account; the row has no second link to it.
    await expect(
      rows.nth(1).getByRole('link', { name: 'person1@example.test', exact: true }),
    ).toHaveAttribute('href', `/admin/users/${USAGE_USERS[1]}`);
    await rows.nth(1).hover();
    await expect(rows.nth(1).getByRole('link', { name: /^Open the account of/ })).toHaveCount(0);
  });

  test('reads a change from a near-zero week as the week before', async ({ page }) => {
    await page.goto('/admin/usage');
    await expect(under(page, 'Turns')).toHaveText('from 7 in the previous 7 days');
    await expect(under(page, 'Estimated cost')).toContainText('from $0.12');
    await expect(under(page, 'Estimated cost')).toContainText('provided models');
    await expect(under(page, 'Estimated cost')).toContainText('whole UTC days');
    // The relay records whole UTC days: the cost is compared with the eight
    // before the eight this week touches, not with the week before.
    await expect(under(page, 'Estimated cost').getByText('from $0.12')).toHaveAttribute(
      'title',
      /^Previous 8 UTC days, [A-Z][a-z]{2} \d+ – [A-Z][a-z]{2} \d+: \$0\.12 \([\d,]+×\)$/,
    );
    await expect(page.locator('dt span', { hasText: /^Estimated cost$/ })).toHaveAttribute(
      'title',
      /^Provided models only: .* The relay records cost by whole UTC day, so this covers .*, which can start before the window and end after it\. An estimate, not a bill\./,
    );
  });

  test('downloads the users shown as CSV, Other included', async ({ page }) => {
    await page.goto('/admin/usage');
    const button = users(page).getByRole('button', { name: 'Download shown users as CSV' });
    await expect(button).toBeVisible();
    const download = page.waitForEvent('download');
    await button.click();
    const file = await download;
    expect(file.suggestedFilename()).toMatch(
      /^usage-users-\d{4}-\d{2}-\d{2}-to-\d{4}-\d{2}-\d{2}\.csv$/,
    );
    const lines = (await readFile(await file.path(), 'utf8')).trim().split('\r\n');
    // The cost column names the UTC days it covers, which the window may not.
    expect(lines[0]).toMatch(
      /^User,Account status,Turns,Tokens,Input tokens,Output tokens,Share of selection \(%\),Estimated cost of provided models \(USD\) over the whole UTC days \d{4}-\d{2}-\d{2} to \d{4}-\d{2}-\d{2}$/,
    );
    expect(lines[2]).toBe(`${USAGE_USERS[1]},Suspended,140,5740000,5600000,140000,29,12.915250`);
    expect(lines.at(-1)).toMatch(/^Other · 21 users,,30,/);
    // The models are all ranked, so that file is the whole list.
    await expect(
      page.getByRole('region', { name: 'Models' }).getByRole('button', {
        name: 'Download models as CSV',
      }),
    ).toBeVisible();
  });

  test('a part of a day is outlined inside its bar: none without tokens, a short bar with a few', async ({
    page,
  }) => {
    await routeAdminUsage(page, (answer, previous) => {
      if (previous) return;
      const first = answer.days[0];
      const last = answer.days[answer.days.length - 1];
      // The window starts late on its first day and ends early on its last.
      first.since = new Date(Date.parse(first.since) + 20 * 3_600_000).toISOString();
      first.usage.totals.tokens_in = 500;
      last.until = new Date(Date.parse(last.since) + 9 * 3_600_000).toISOString();
      last.usage.totals.tokens_in = 0;
    });
    await page.goto('/admin/usage');
    const days = page.getByRole('region', { name: 'Input tokens by day' }).getByRole('link');
    await expect(days.first()).toHaveAccessibleName(/\(part of the day\)/);
    await expect(days.last()).toHaveAccessibleName(/\(part of the day\)/);
    const drawn = (day: typeof days) =>
      day.locator('span').evaluate((bar) => {
        const style = getComputedStyle(bar);
        return {
          height: bar.getBoundingClientRect().height,
          room: bar.parentElement!.getBoundingClientRect().height,
          outline: style.outlineStyle,
          fill: style.backgroundColor,
        };
      });
    const none = await drawn(days.last());
    expect(none.height).toBe(0);
    expect(none.outline).toBe('none');
    expect(none.fill).toBe('rgba(0, 0, 0, 0)');
    // The smallest bar, 2% of the chart, its outline adding nothing to it.
    const few = await drawn(days.first());
    expect(few.outline).toBe('solid');
    expect(few.height).toBeGreaterThan(2);
    expect(Math.abs(few.height - few.room * 0.02)).toBeLessThanOrEqual(0.5);
  });
});

test.describe('at 1,440px', () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test('the rankings sit side by side, and an id stays on one line', async ({ page }) => {
    await page.goto('/admin/usage');
    await expect(users(page).getByText('Suspended', { exact: true })).toBeVisible();
    const above = (await users(page).boundingBox())!;
    const below = (await page.getByRole('region', { name: 'Models' }).boundingBox())!;
    expect(below.y).toBe(above.y);
    expect(below.x).toBeGreaterThan(above.x + above.width);
    // The user, named as every admin page names an account: the end of an ID no name stands for.
    const name = users(page).getByRole('button', { name: `…${USAGE_USERS[0].slice(-6)}` });
    expect((await name.boundingBox())!.height).toBeLessThan(24);
    await expectNoSpill(page);
  });
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 404, height: 760 } });

  test('a status fits beside a long name, and the cost stays in the headline', async ({ page }) => {
    await page.goto('/admin/usage');
    await expect(users(page).getByText('Suspended', { exact: true })).toBeVisible();
    await expect(users(page).getByText('Est. cost', { exact: true })).toBeHidden();
    await expect(page.locator('dt', { hasText: /^Estimated cost$/ })).toBeVisible();
    await expectNoSpill(page);
  });
});
