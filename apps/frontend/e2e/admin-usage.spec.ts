import { readFile } from 'node:fs/promises';
import { type Page } from '@playwright/test';
import { expect, test } from './network-change';
import { asUsageAdministrator, USAGE_USERS } from './adminUsageFixtures';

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
    .locator('xpath=following-sibling::dd[2]');

/** Every row of the rankings ends inside its list, and the page does not scroll sideways. */
async function expectNoSpill(page: Page) {
  for (const region of ['Users', 'Models']) {
    const list = page.getByRole('region', { name: region });
    const box = (await list.boundingBox())!;
    for (const row of await list.getByRole('listitem').all()) {
      const item = (await row.boundingBox())!;
      expect(item.x + item.width).toBeLessThanOrEqual(box.x + box.width + 0.5);
      expect(await row.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
    }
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
    const rows = users(page).getByRole('listitem');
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
    await expect(page.locator('dt', { hasText: /^Estimated cost$/ })).toHaveAttribute(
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
});

test.describe('at 1,440px', () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test('with a cost column the rankings stack, so an id stays on one line', async ({ page }) => {
    await page.goto('/admin/usage');
    await expect(users(page).getByText('Suspended', { exact: true })).toBeVisible();
    const above = (await users(page).boundingBox())!;
    const below = (await page.getByRole('region', { name: 'Models' }).boundingBox())!;
    expect(below.y).toBeGreaterThan(above.y + above.height);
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
