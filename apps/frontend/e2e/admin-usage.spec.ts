import { readFile } from 'node:fs/promises';
import { type Locator, type Page } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';
import { asUsageAdministrator, routeAdminUsage, USAGE_USERS } from './adminUsageFixtures';

test.beforeEach(async ({ page }) => {
  await asUsageAdministrator(page);
});
test.afterEach(noUnknownCalls);

const users = (page: Page) => page.getByRole('region', { name: 'Users' });

// By role: the outline of the figures has the same terms, hidden from roles, and stands in the
// document for a moment beside them.
const under = (page: Page, label: string) =>
  page
    .getByRole('term')
    .filter({ hasText: new RegExp(`^${label}$`) })
    .locator('xpath=following-sibling::dd[2]');

const ranked = (ranking: Locator) => ranking.locator('tbody tr');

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

    await expect(
      rows.nth(1).getByRole('link', { name: 'person1@example.test', exact: true }),
    ).toHaveAttribute('href', `/admin/users/${USAGE_USERS[1]}`);
    await rows.nth(1).hover();
    await expect(rows.nth(1).getByRole('link', { name: /^Open the account of/ })).toHaveCount(0);
  });

  test('reads a change from a near-zero week as the week before', async ({ page }) => {
    await page.goto('/admin/usage');
    // The outline has places of the same names until it has faded.
    await expect(page.locator('[data-outline]')).toHaveCount(0);
    await expect(under(page, 'Turns')).toHaveText('from 7 in the previous 7 days');
    await expect(under(page, 'Estimated cost')).toContainText('from $0.12');
    await expect(under(page, 'Estimated cost')).toContainText('provided models');
    await expect(under(page, 'Estimated cost')).toContainText('whole UTC days');
    // The relay records whole UTC days: the cost is compared with the eight before the eight this
    // week touches.
    await expect(under(page, 'Estimated cost').getByText('from $0.12')).toHaveAttribute(
      'title',
      /^Previous 8 UTC days, \d+ [A-Z][a-z]{2} to \d+ [A-Z][a-z]{2}: \$0\.12 \([\d,]+×\)$/,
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
    expect(lines[0]).toMatch(
      /^User,Account status,Turns,Tokens,Input tokens,Output tokens,Share of selection \(%\),Estimated cost of provided models \(USD\) over the whole UTC days \d{4}-\d{2}-\d{2} to \d{4}-\d{2}-\d{2}$/,
    );
    expect(lines[2]).toBe(`${USAGE_USERS[1]},Suspended,140,5740000,5600000,140000,29,12.915250`);
    expect(lines.at(-1)).toMatch(/^Other · 21 users,,30,/);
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
      first.since = new Date(Date.parse(first.since) + 20 * 3_600_000).toISOString();
      first.usage.totals.tokens_in = 500;
      last.until = new Date(Date.parse(last.since) + 9 * 3_600_000).toISOString();
      last.usage.totals.tokens_in = 0;
    });
    await page.goto('/admin/usage');
    await page.getByRole('button', { name: 'Input tokens', exact: true }).click();
    const days = page.getByRole('region', { name: 'Input tokens per day' }).getByRole('link');
    await expect(days.first()).toHaveAccessibleName(/\(part of the day\)/);
    await expect(days.last()).toHaveAccessibleName(/\(part of the day\)/);
    const drawn = (day: typeof days) =>
      day
        .locator('span')
        .first()
        .evaluate((bar) => {
          const style = getComputedStyle(bar);
          return {
            height: bar.getBoundingClientRect().height,
            room: bar.parentElement!.getBoundingClientRect().height,
            outline: style.outlineStyle,
            fill: style.backgroundColor,
          };
        });
    // The bar's colour fades as the measure changes.
    await expect.poll(async () => (await drawn(days.last())).fill).toBe('rgba(0, 0, 0, 0)');
    const none = await drawn(days.last());
    expect(none.height).toBe(0);
    expect(none.outline).toBe('none');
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
    const name = users(page).getByRole('button', { name: `…${USAGE_USERS[0].slice(-6)}` });
    expect((await name.boundingBox())!.height).toBeLessThan(24);
    await expectNoSpill(page);
  });
});

for (const { width, touch } of [
  { width: 1440, touch: false },
  { width: 1024, touch: false },
  { width: 1024, touch: true },
  { width: 390, touch: true },
]) {
  test.describe(`at ${width}px${touch ? ' with touch' : ''}`, () => {
    test.use({ viewport: { width, height: 900 }, hasTouch: touch, isMobile: touch });

    for (const figures of ['the figures', 'very large figures', 'the first figures'])
      test(`nothing moves as ${figures} arrive`, async ({ page }) => {
        // Agents that report nothing from a cache, and no turn in the week before.
        if (figures === 'the first figures')
          await routeAdminUsage(page, ({ summary }, previous) => {
            if (previous) Object.assign(summary, { run_count: 0, totals: null });
            else Object.assign(summary.totals!, { cache_read: null });
          });
        if (figures === 'very large figures')
          await routeAdminUsage(page, ({ summary, provided_cost }, previous) => {
            summary.run_count = previous ? 87_654_321 : 98_765_432;
            summary.totals!.tokens_in = 9_876_543_210_000;
            provided_cost.cost_microusd = 98_765_432_120_000;
            provided_cost.previous.cost_microusd = 87_654_321_120_000;
          });
        let release!: () => void;
        const released = new Promise<void>((resolve) => {
          release = resolve;
        });
        await page.route('**/api/admin/agent/usage?*', async (route) => {
          await released;
          return route.fallback();
        });
        const words = ['Turns', 'Input tokens', 'Output tokens', 'Per day', 'Users'];
        // Where the rankings are stacked, only the answer says how many users are over the models.
        if (width === 1440) words.push('Models');
        const places = (within: string) =>
          page.evaluate(
            ([parts, named]) =>
              (named as string[]).map((text) => {
                const found = [...document.querySelectorAll(`${parts} dt, ${parts} h2`)];
                const { x, y } = found
                  .find((element) => element.textContent === text)!
                  .getBoundingClientRect();
                return [text, x, y];
              }),
            [within, words],
          );
        await page.goto('/admin/usage');
        // One for the figures in all, and one for the days and the rankings.
        await expect(page.locator('[data-outline]')).toHaveCount(2);
        const before = await places('[data-outline]');
        release();
        await expect(users(page)).toBeVisible();
        await expect(page.locator('[data-outline]')).toHaveCount(0);
        expect(await places('.admin-canvas')).toEqual(before);
      });
  });
}

test.describe('days typed into the fields', () => {
  const FEBRUARY = 'since=2026-02-10T00:00:00.000Z&until=2026-02-19T00:00:00.000Z';
  const field = (page: Page, name: string) => page.getByLabel(name, { exact: true });

  /** The windows asked for, each once and without the ones they are compared with. */
  async function open(page: Page) {
    const asked: string[] = [];
    page.on('request', (request) => {
      const url = new URL(request.url());
      if (!url.pathname.endsWith('/admin/agent/usage')) return;
      const [since, until] = ['since', 'until'].map((key) => url.searchParams.get(key)!);
      const days = `${since.slice(0, 10)} ${until.slice(0, 10)}`;
      if (asked.every((earlier) => !earlier.startsWith(until.slice(0, 10)))) asked.push(days);
    });
    await page.goto(`/admin/usage?${FEBRUARY}`);
    await expect(users(page)).toBeVisible();
    asked.length = 0;
    return asked;
  }

  for (const { name, into, before, keys, delay, from, to, until } of [
    // The month is 1 before it is 12, a day 2 before it is 28, and a year 2 before it is 2026.
    {
      name: 'a whole date into To',
      into: 'To',
      before: [],
      keys: '03282026',
      delay: 60,
      from: '2026-02-10',
      to: '2026-03-28',
      until: '2026-03-29',
    },
    {
      name: 'only the day into To',
      into: 'To',
      before: ['ArrowRight'],
      keys: '28',
      delay: 60,
      from: '2026-02-10',
      to: '2026-02-28',
      until: '2026-03-01',
    },
    {
      name: 'a whole date into From',
      into: 'From',
      before: [],
      keys: '12282025',
      delay: 60,
      from: '2025-12-28',
      to: '2026-02-18',
      until: '2026-02-19',
    },
    {
      name: 'only the day into From, slowly',
      into: 'From',
      before: ['ArrowRight'],
      keys: '14',
      delay: 900,
      from: '2026-02-14',
      to: '2026-02-18',
      until: '2026-02-19',
    },
    {
      name: 'only the day into To, slowly',
      into: 'To',
      before: ['ArrowRight'],
      keys: '28',
      delay: 900,
      from: '2026-02-10',
      to: '2026-02-28',
      until: '2026-03-01',
    },
  ]) {
    test(name, async ({ page }) => {
      const asked = await open(page);
      await field(page, into).focus();
      for (const key of before) await page.keyboard.press(key);
      await page.keyboard.type(keys, { delay });
      const window = new RegExp(`since=${from}T00%3A00%3A00\\.000Z&until=${until}T00%3A00`);
      await expect(page).toHaveURL(window);
      await expect(field(page, 'From')).toHaveValue(from);
      await expect(field(page, 'To')).toHaveValue(to);
      await expect(field(page, into)).toBeFocused();
      await expect(page.getByText(/ Showing /)).toHaveCount(0);
      if (delay < 600) expect(new Set(asked)).toEqual(new Set([`${from} ${until}`]));
      await page.keyboard.press('Tab');
      await expect(page).toHaveURL(window);
    });
  }

  test('a day passed over in the calendar is not read, and the one chosen is at once', async ({
    page,
  }) => {
    const asked = await open(page);
    const to = field(page, 'To');
    // Chromium's calendar opens from the button at the end of the field.
    const { width, height } = (await to.boundingBox())!;
    const openCalendar = () => to.click({ position: { x: width - 16, y: height / 2 } });
    await openCalendar();
    for (const day of ['19', '20', '21']) {
      await page.keyboard.press('ArrowRight');
      await expect(to).toHaveValue(`2026-02-${day}`);
      await page.waitForTimeout(100);
    }
    expect(asked).toEqual([]);
    await expect(page).toHaveURL(/until=2026-02-22/);
    expect(new Set(asked)).toEqual(new Set(['2026-02-10 2026-02-22']));

    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/until=2026-02-23/, { timeout: 400 });
    expect(new Set(asked)).toEqual(new Set(['2026-02-10 2026-02-22', '2026-02-10 2026-02-23']));
  });

  test('days that make no window stay in the fields, and the figures say which they are of', async ({
    page,
  }) => {
    const asked = await open(page);
    await field(page, 'To').focus();
    await page.keyboard.press('ArrowRight');
    await page.keyboard.type('02');
    await expect(
      page.getByText(/^From is after To\. Showing 10 Feb( 2026)? to 18 Feb( 2026)?\.$/),
    ).toBeVisible();
    await expect(field(page, 'To')).toHaveValue('2026-02-02');
    await page.keyboard.type('2036');
    await expect(
      page.getByText(/^To is after today, .* Showing 10 Feb( 2026)? to 18 Feb( 2026)?\.$/),
    ).toBeVisible();
    await expect(field(page, 'To')).toHaveValue('2036-02-02');
    await expect(field(page, 'From')).toHaveValue('2026-02-10');
    await expect(page).toHaveURL(/since=2026-02-10.*until=2026-02-19/);
    expect(asked).toEqual([]);
  });
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 404, height: 760 }, hasTouch: true, isMobile: true });

  test('a row says its share and cost under its name, and its way to Activity is in reach', async ({
    page,
  }) => {
    await page.goto('/admin/usage');
    const row = ranked(users(page)).first();
    await expect(row.getByText('41% share, $21.4000 est. cost')).toBeVisible();
    const link = row.getByRole('link', { name: /^Open .* in Activity$/ });
    await expect(link).toHaveCSS('opacity', '1');
    const { width, height } = (await link.boundingBox())!;
    expect(Math.min(width, height)).toBeGreaterThanOrEqual(44);
    await expectNoSpill(page);
  });

  test('the days of a window are chosen under the title', async ({ page }) => {
    await page.goto('/admin/usage');
    await page.getByRole('combobox', { name: 'Turn created' }).click();
    await page.getByRole('option', { name: 'Dates…' }).click();
    const [from, to] = [
      page.getByLabel('From', { exact: true }),
      page.getByLabel('To', { exact: true }),
    ];
    await expect(from).toBeVisible();
    await from.fill('2026-01-05');
    await to.fill('2026-01-07');
    await expect(page).toHaveURL(/since=2026-01-05T00%3A00%3A00\.000Z&until=2026-01-08T00%3A00/);
    const [first, last] = [(await from.boundingBox())!, (await to.boundingBox())!];
    expect(last.y).toBeGreaterThanOrEqual(first.y + first.height);
    expect(last.x).toBe(first.x);
    for (const box of [first, last]) expect(box.x + box.width).toBe(404 - 16);
    await expectNoSpill(page);
  });

  test('a number of turns too long for its bar is shortened over it, and in full in words', async ({
    page,
  }) => {
    await routeAdminUsage(page, (answer) => {
      for (const day of answer.days) day.usage.run_count = 12_345_678;
    });
    await page.goto('/admin/usage');
    const days = page.getByRole('region', { name: 'Turns per day' });
    const [first, second] = [0, 1].map((at) => days.getByText('12.3M', { exact: true }).nth(at));
    const [left, right] = [(await first.boundingBox())!, (await second.boundingBox())!];
    expect(left.x + left.width).toBeLessThanOrEqual(right.x);
    await expect(days.getByText(/ · 12,345,678 turns$/)).toBeVisible();
    await expect(days.getByRole('link').first()).toHaveAttribute('title', /: 12,345,678$/);
    await page.setViewportSize({ width: 1440, height: 900 });
    await expect(days.getByText('12,345,678', { exact: true }).first()).toBeVisible();
    await expect(days.getByText('12.3M', { exact: true }).first()).toBeHidden();
  });

  test('the cost of each day fits over its bar, and beside the other measures', async ({
    page,
  }) => {
    await routeAdminUsage(page, (answer) => {
      for (const day of answer.provided_cost.by_day) day.cost_microusd = 1_234_567_890;
    });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/admin/usage');
    const measures = page.getByRole('group', { name: 'Chart' });
    await measures.getByRole('button', { name: 'Cost' }).tap();
    expect(await measures.evaluate((bar) => bar.scrollWidth - bar.clientWidth)).toBe(0);
    const days = page.getByRole('region', { name: 'Estimated cost per day' });
    const [first, second] = [0, 1].map((at) => days.getByText('$1,235', { exact: true }).nth(at));
    const [left, right] = [(await first.boundingBox())!, (await second.boundingBox())!];
    expect(left.x + left.width).toBeLessThanOrEqual(right.x);
    await expect(days.getByText(/ · \$1,234\.57 estimated · /)).toBeVisible();
    await expectNoSpill(page);
    // Where the four measures have no room, their bar scrolls, and not the page.
    for (const width of [360, 320]) {
      await page.setViewportSize({ width, height: 640 });
      await expectNoSpill(page);
      const bar = (await measures.locator('xpath=..').boundingBox())!;
      expect(bar.x).toBeGreaterThanOrEqual(0);
      expect(bar.x + bar.width).toBeLessThanOrEqual(width);
    }
  });

  test('a day whose requests have no price has a dash and no bar', async ({ page }) => {
    await routeAdminUsage(page, ({ provided_cost }) => {
      const [first, second] = provided_cost.by_day;
      Object.assign(first, { cost_microusd: 0, requests: 7, unpriced_requests: 7 });
      Object.assign(second, { cost_microusd: 1_200_000, requests: 9, unpriced_requests: 2 });
      provided_cost.unpriced_requests = 9;
    });
    await page.goto('/admin/usage');
    await expect(page.getByText('Not in the cost: 9 requests without a price.')).toBeVisible();
    await page.getByRole('group', { name: 'Chart' }).getByRole('button', { name: 'Cost' }).tap();
    const days = page.getByRole('region', { name: 'Estimated cost per day' }).getByRole('link');
    await expect(days.first()).toHaveText('—', { useInnerText: true });
    await expect(days.first()).toHaveAccessibleName(/ · 7 requests, no price$/);
    await expect(days.nth(1)).toHaveAccessibleName(
      / · \$1\.20 estimated · 9 requests, 2 with no price$/,
    );
    await expectNoSpill(page);
  });

  test('the cost of requests without a price is said in full on the narrowest phone', async ({
    page,
  }) => {
    await routeAdminUsage(page, ({ provided_cost: cost }) => {
      Object.assign(cost, {
        cost_microusd: 0,
        requests: 98_765_432,
        unpriced_requests: 98_765_432,
      });
    });
    await page.setViewportSize({ width: 320, height: 640 });
    await page.goto('/admin/usage');
    const note = page.getByText('98,765,432 requests, no price');
    await expect(note).toBeVisible();
    const box = (await note.boundingBox())!;
    expect(box.x + box.width).toBeLessThanOrEqual(320 - 16);
    await expectNoSpill(page);
  });

  test('the days under the bars never run into each other on the narrowest phone', async ({
    page,
  }) => {
    await routeAdminUsage(page);
    await page.setViewportSize({ width: 320, height: 640 });
    await page.goto('/admin/usage');
    const days = page.getByRole('region', { name: 'Turns per day' });
    const labels = days.locator('span').filter({ hasText: /^\d+ [A-Z][a-z]{2}$/, visible: true });
    await expect(labels.first()).toBeVisible();
    const boxes = await labels.evaluateAll((all) =>
      all.map((label) => {
        const { left, right } = label.getBoundingClientRect();
        return { left, right };
      }),
    );
    // Each of them is named: the first with its month, the others by their number.
    expect(boxes).toHaveLength(await days.getByRole('link').count());
    for (const [index, { left }] of boxes.slice(1).entries())
      expect(left).toBeGreaterThan(boxes[index].right);
    await expectNoSpill(page);
  });

  test('large totals are shortened where they have no room, and in full where they do', async ({
    page,
  }) => {
    await routeAdminUsage(page, (answer, previous) => {
      if (previous) return;
      const [first] = answer.by_user.groups;
      first.usage.run_count = 98_765_432;
      answer.provided_cost.by_user[first.key] = 1_234_567_890;
      answer.provided_cost.cost_microusd = 98_765_432_120_000;
    });
    await page.goto('/admin/usage');
    const cost = page.locator('dt', { hasText: /^Estimated cost$/ }).locator('xpath=../dd[1]');
    const row = ranked(users(page)).first();
    const [turns, rowCost] = [row.locator('td').nth(1), row.locator('td').nth(3)];
    /** On one line, and inside the padding of its cell. */
    const fits = async (value: Locator, line: number) => {
      expect((await value.boundingBox())!.height).toBeLessThanOrEqual(line + 0.5);
      const spill = await value.evaluate((element) => {
        const words = document.createRange();
        words.selectNodeContents(element);
        const { paddingRight } = getComputedStyle(element);
        const edge = element.getBoundingClientRect().right - parseFloat(paddingRight);
        return words.getBoundingClientRect().right - edge;
      });
      expect(spill).toBeLessThanOrEqual(0.5);
    };
    await expect(turns).toHaveText('98.8M', { useInnerText: true });
    await expect(row).toHaveAttribute('title', /98,765,432 turns/);
    await expect(cost).toHaveText('$98.8M', { useInnerText: true });
    await expect(cost.locator('[title]')).toHaveAttribute('title', '$98,765,432.12');
    await fits(cost, 28);
    await fits(turns, 100);
    await expect(row).toContainText('$1,234.5679 est. cost');
    await expectNoSpill(page);

    // Two rankings side by side, whose columns are as narrow.
    await page.setViewportSize({ width: 1440, height: 900 });
    await expect(cost).toHaveText('$98,765,432.12', { useInnerText: true });
    await fits(cost, 28);
    await expect(turns).toHaveText('98.8M', { useInnerText: true });
    await expect(rowCost).toHaveText('$1,235', { useInnerText: true });
    for (const cell of [turns, rowCost]) await fits(cell, 60);

    // One over the other.
    await page.setViewportSize({ width: 1024, height: 768 });
    await expect(cost).toHaveText('$98.8M', { useInnerText: true });
    await expect(turns).toHaveText('98,765,432', { useInnerText: true });
    await expect(rowCost).toHaveText('$1,234.5679', { useInnerText: true });
    for (const cell of [turns, rowCost]) await fits(cell, 60);
    await expectNoSpill(page);
  });

  test('a status fits beside a long name, and the cost stays in the headline', async ({ page }) => {
    await page.goto('/admin/usage');
    await expect(users(page).getByText('Suspended', { exact: true })).toBeVisible();
    await expect(users(page).getByText('Est. cost', { exact: true })).toBeHidden();
    await expect(page.locator('dt', { hasText: /^Estimated cost$/ })).toBeVisible();
    await expectNoSpill(page);
  });
});

test.describe('held to one user, on a phone', () => {
  test.use({ viewport: { width: 390, height: 600 }, hasTouch: true });

  test('keeps the pressed row in place, and the user in sight over the figures', async ({
    page,
  }) => {
    await page.goto('/admin/usage');
    const row = users(page).locator('button[data-ranked]').first();
    await row.scrollIntoViewIfNeeded();
    const before = (await row.boundingBox())!.y;
    await row.tap();
    await expect(page.locator('[data-part]').first()).toBeVisible();
    expect((await row.boundingBox())!.y).toBeCloseTo(before, 0);
    // The header is over the scrolled page, and the chip right under it.
    const chip = page.getByRole('button', { name: 'Remove the filter User' });
    await page.getByRole('region', { name: 'Models' }).scrollIntoViewIfNeeded();
    await expect(chip).toBeInViewport();
    await chip.tap();
    await expect(row).toHaveAttribute('aria-pressed', 'false');
    await expect(row).toBeFocused();
  });

  test('keeps a pressed model in place, though the users over it get fewer', async ({ page }) => {
    await routeAdminUsage(page, (answer) => {
      if (new URL(page.url()).searchParams.get('model')) answer.by_user.groups.splice(1);
    });
    await page.goto('/admin/usage');
    const models = page.getByRole('region', { name: 'Models' });
    const row = models.locator('button[data-ranked]').first();
    await row.scrollIntoViewIfNeeded();
    const before = (await row.boundingBox())!.y;
    await row.tap();
    await expect(ranked(users(page))).toHaveCount(2);
    await expect(row).toHaveAttribute('aria-pressed', 'true');
    expect(Math.abs((await row.boundingBox())!.y - before)).toBeLessThanOrEqual(1);
  });
});
