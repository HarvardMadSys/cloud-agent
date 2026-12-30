import type { Page } from '@playwright/test';

import {
  noStartups,
  startupOf,
  startupPage,
  startupSummary,
  UNTIL,
} from '../src/app/(agents)/admin/measurements/startups/startupTestFixtures';
import { step, watchShifts } from './adminPages';
import { routeStartups } from './adminStartupsFixtures';
import { TURN_DETAIL } from './adminTabFixtures';
import { noUnknownCalls } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

const PATH = '/admin/measurements';
const workspace = (page: Page) => page.locator('#agents-workspace');
const table = (page: Page, name: string) => page.getByRole('table', { name, exact: true });
const names = (page: Page) => table(page, 'Startups').getByRole('button');
const list = (page: Page) => page.getByRole('region', { name: 'Startups', exact: true });
const query = (page: Page) => new URL(page.url()).search;
const daysOf = (period: URLSearchParams) =>
  (Date.parse(period.get('until')!) - Date.parse(period.get('since')!)) / 86_400_000;
const view = (page: Page, name: string) =>
  page.getByRole('group', { name: 'Views' }).getByRole('button', { name });

test.afterEach(noUnknownCalls);

test('Measurements opens with how turns start, and reads nothing of the profiler', async ({
  page,
}) => {
  const asked = await routeStartups(page);
  await page.goto(PATH);
  await expect(names(page).first()).toBeVisible();
  await expect(workspace(page)).toContainText('1,644');
  await expect(table(page, 'Startups by path and agent')).toBeVisible();
  await expect(table(page, 'Stages')).toBeVisible();
  expect(query(page)).toBe('');
  expect(asked.summary).toHaveLength(1);
  await expect(page.getByRole('button', { name: 'Turn on' })).toHaveCount(0);
  // The last read that Admin sends ahead of any click.
  await expect.poll(() => asked.others).toContain('/v1/admin/account-mail');
  expect(asked.profiler).toEqual([]);

  await view(page, 'Terminals and files').click();
  await expect(page.getByRole('heading', { name: 'Samples' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Turn on' })).toBeVisible();
  expect(query(page)).toBe('?view=samples');
  expect(asked.profiler.length).toBeGreaterThan(0);
  await view(page, 'Startup').click();
  await expect(names(page).first()).toBeVisible();
  expect(query(page)).toBe('');
});

test('a group, its startups and one of them are read by keyboard alone', async ({ page }) => {
  const asked = await routeStartups(page);
  await page.goto(PATH);
  await expect(names(page).first()).toBeVisible();
  await table(page, 'Startups by path and agent')
    .getByRole('button', { name: 'Live sandbox reused, Claude Code 2.1.0' })
    .press('Enter');
  const group = '?agent=claude-code&version=2.1.0&profile=untrusted-kata-v1&path=reuse_live';
  await expect.poll(() => query(page)).toBe(group);
  await expect(names(page)).toHaveCount(9);
  expect(asked.list.at(-1)!.get('path')).toBe('reuse_live');
  expect(asked.summary.at(-1)!.get('path')).toBe('reuse_live');

  // The focus is at the stages now, which say what they are held to.
  const stages = page.getByRole('region', { name: 'Stages', exact: true });
  await expect(stages).toContainText('Live sandbox reused · Claude Code 2.1.0');
  await expect(stages.getByRole('heading', { name: 'Stages' })).toBeFocused();
  await page.keyboard.press('Tab');
  await page.keyboard.press('Tab');
  await expect(stages.getByRole('button', { name: 'Clear filters' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect.poll(() => query(page)).toBe('');
  // The button is gone, and the focus is where it stood.
  await expect(stages.getByRole('heading', { name: 'Stages' })).toBeFocused();
  await expect(names(page)).toHaveCount(16);

  const second = names(page).nth(1);
  await second.focus();
  await page.keyboard.press('Enter');
  const drawer = page.getByRole('dialog');
  await expect(drawer).toHaveAccessibleName('Startup · new sandbox');
  await expect(drawer.getByRole('table', { name: 'Where the time went' })).toBeVisible();
  expect(query(page)).toBe('?startup=2');
  await page.keyboard.press('j');
  await expect(drawer).toHaveAccessibleName('Startup · live sandbox reused');
  await expect.poll(() => query(page)).toBe('?startup=3');
  await page.keyboard.press('k');
  await expect(drawer).toHaveAccessibleName('Startup · new sandbox');
  await page.keyboard.press('Escape');
  await expect(drawer).toHaveCount(0);
  await expect(second).toBeFocused();
  expect(query(page)).toBe('');
});

test('Back closes the drawer, and Forward opens it again', async ({ page }) => {
  await routeStartups(page);
  await page.goto(`${PATH}?days=30`);
  await names(page).nth(1).click();
  const drawer = page.getByRole('dialog');
  await expect(drawer).toBeVisible();
  await page.goBack();
  await expect(drawer).toHaveCount(0);
  expect(query(page)).toBe('?days=30');
  await page.goForward();
  await expect(drawer).toBeVisible();
  expect(query(page)).toBe('?days=30&startup=2');
});

test('the parts of a startup are not made to look as if they added up', async ({ page }) => {
  await routeStartups(page);
  await page.goto(`${PATH}?startup=2`);
  const timeline = page.getByRole('dialog').getByRole('table', { name: 'Where the time went' });
  await expect(timeline.getByRole('columnheader')).toHaveText(['Stage', 'Duration']);
  await expect(timeline.getByText('Total', { exact: true })).toHaveCount(0);
  await expect(timeline).not.toContainText('%');
  // The clone's bar and that of the sandbox beside it are over the same part of the startup.
  const bar = async (name: string) => {
    const row = timeline.getByRole('row').filter({ hasText: name });
    return (await row.locator('[aria-hidden] > div').boundingBox())!;
  };
  const [clone, sandbox] = [await bar('Cloning the repository'), await bar('Getting the sandbox')];
  expect(clone.x + clone.width).toBeGreaterThan(sandbox.x);
  // What the sandbox manager did lies inside the stage that called it.
  const start = await bar('Starting the container');
  expect(start.x).toBeGreaterThanOrEqual(sandbox.x);
  expect(start.x + start.width).toBeLessThanOrEqual(sandbox.x + sandbox.width + 1);
});

test('a page of the list that found none goes on to the next', async ({ page }) => {
  const asked = await routeStartups(page, {
    list: (query) =>
      query.has('cursor')
        ? startupPage({ startups: [startupOf(90, { state: 'lost', duration_ms: null })] })
        : startupPage({ startups: [], next_cursor: 'cursor-1' }),
  });
  await page.goto(`${PATH}?state=lost`);
  await expect(list(page)).toContainText('None among the newest turns that were looked through.');
  await list(page).getByRole('button', { name: 'Show more startups' }).click();
  await expect(names(page)).toHaveCount(1);
  // The page's own first read may be sent ahead between these two.
  const further = asked.list.filter((one) => one.has('cursor'));
  expect(further.map((one) => one.get('state'))).toEqual(['lost']);
  await expect(list(page).getByRole('button', { name: 'Show more startups' })).toHaveCount(0);
});

for (const [when, answer, words] of [
  ['no turn started', noStartups(), 'No turn started in the last 7 days.'],
  [
    'nothing is recorded yet',
    noStartups({ recorded_since: null }),
    'No startup has been recorded yet.',
  ],
] as const)
  test(`it says so when ${when}`, async ({ page }) => {
    await routeStartups(page, {
      summary: () => answer,
      list: () => startupPage({ startups: [] }),
    });
    await page.goto(PATH);
    await expect(workspace(page)).toContainText(words);
    await expect(page.getByRole('table')).toHaveCount(0);
  });

test('a period with too many startups offers the shorter ones', async ({ page }) => {
  await routeStartups(page, {
    summary: (query) => (daysOf(query) > 30 ? 422 : startupSummary({ stages_one_in: 12 })),
  });
  await page.goto(`${PATH}?days=90`);
  await expect(workspace(page)).toContainText('This period has too many startups to add up.');
  await expect(names(page).first()).toBeVisible();
  await page.getByRole('button', { name: 'Last 30 days' }).click();
  await expect.poll(() => query(page)).toBe('?days=30');
  await expect(page.getByRole('region', { name: 'Stages', exact: true })).toContainText(
    'From one in 12 startups',
  );
});

test("a turn's page leads to the startup of each of its runs, and Back returns", async ({
  page,
}) => {
  const runs = [
    startupOf(2, { job_id: 'ajob_1', attempt_no: 2 }),
    startupOf(1, { job_id: 'ajob_1', state: 'failed', duration_ms: 31_200 }),
  ];
  const asked = await routeStartups(page, { list: () => startupPage({ startups: runs }) });
  const at = startupOf(1).started_at;
  const attempts = [1, 2].map((no) => ({
    attempt_id: no,
    attempt_no: no,
    host: 'runner-a',
    physical_host: 'atlas',
    status: no === 1 ? 'superseded' : 'finished',
    started_at: at,
    finished_at: at,
  }));
  await page.route('**/api/admin/agent/runs/ajob_1', (route) =>
    route.fulfill({ json: { ...TURN_DETAIL, attempts } }),
  );
  await page.goto('/admin/runs/ajob_1');
  const fact = page.locator('dl div').filter({ has: page.locator('dt', { hasText: 'Startup' }) });
  await expect(fact).toContainText('Run 1');
  await expect(fact.getByRole('link')).toHaveText(['31.20 s', '6.93 s']);
  expect(asked.list).toHaveLength(1);
  expect(asked.list[0].get('job_id')).toBe('ajob_1');
  await fact.getByRole('link', { name: '6.93 s' }).click();
  await expect(page).toHaveURL(/\/admin\/measurements\?turn=ajob_1&startup=2$/);
  await expect(page.getByRole('dialog')).toHaveAccessibleName('Startup · new sandbox');
  await expect(list(page)).toContainText('From any time');
  await page.goBack();
  await expect(page).toHaveURL(/\/admin\/runs\/ajob_1$/);
});

test('a later visit opens with what the last one read, while it reads again', async ({ page }) => {
  let held = false;
  await routeStartups(page, {}, () =>
    held ? new Promise<void>(() => undefined) : Promise.resolve(),
  );
  const link = (name: string) =>
    page.getByRole('navigation', { name: 'Admin sections' }).getByRole('link', { name });
  await page.goto(PATH);
  await expect(names(page).first()).toBeVisible();
  await expect(table(page, 'Stages')).toBeVisible();
  await link('Audit log').click();
  await expect(page.getByRole('heading', { level: 1, name: 'Audit log' })).toBeVisible();
  held = true;
  await link('Measurements').click();
  await expect(page.getByRole('heading', { level: 1, name: 'Measurements' })).toBeVisible();
  await expect(names(page).first()).toBeVisible();
  await expect(workspace(page)).toContainText('1,644');
  await expect(table(page, 'Stages')).toBeVisible();
  expect(await workspace(page).innerText()).not.toMatch(/Loading/);
});

for (const { width, touch } of [
  { width: 1440, touch: false },
  { width: 1024, touch: false },
  { width: 390, touch: true },
])
  test.describe(`at ${width}px${touch ? ' with touch' : ''}`, () => {
    test.use({ viewport: { width, height: 900 }, hasTouch: touch, isMobile: touch });

    for (const [when, now] of [
      ['', UNTIL],
      // A day has its year then, and takes more room.
      [' in the year after', '2027-01-02T12:00:00Z'],
    ])
      test(`nothing moves as each answer arrives${when}`, async ({ page }) => {
        await page.clock.setFixedTime(new Date(now));
        const held = new Map<string, () => void>();
        // A period from before stages were recorded, with very many of them.
        const late = startupSummary({
          stages_one_in: 12,
          recorded_since: startupOf(9).started_at,
          never_started: 0,
        });
        const asked = await routeStartups(
          page,
          { summary: (query) => (daysOf(query) > 7 ? late : startupSummary()) },
          (read) => new Promise<void>((resolve) => held.set(read, resolve)),
        );
        const places = () =>
          page.evaluate(() =>
            [
              'h1',
              'dl',
              '#startup-groups-heading',
              '#startup-stages-heading',
              '#startups-heading',
            ].map((one) => {
              const place = document
                .querySelector(`#agents-workspace ${one}`)
                ?.getBoundingClientRect();
              return { one, x: place?.x, y: place?.y };
            }),
          );
        await page.goto(PATH);
        const groups = page.getByRole('heading', { name: 'By path and agent' });
        await expect(groups).toBeVisible();
        await expect.poll(() => [...held.keys()].sort()).toEqual(['startups', 'summary']);
        const above = (await places()).slice(0, 3);
        const answer = (read: string) => {
          held.get(read)!();
          held.delete(read);
        };
        // The list stands under rows of any number, so it comes once those are there.
        answer('startups');
        await page.waitForTimeout(300);
        await expect(page.getByRole('heading', { name: 'Startups', exact: true })).toBeHidden();
        answer('summary');
        await expect(names(page).first()).toBeVisible();
        const all = await places();
        expect(all.slice(0, 3)).toEqual(above);

        // Another period: what is shown stays until its answers come, and nothing moves then.
        const reads = asked.summary.length;
        await page.getByRole('combobox', { name: 'Period' }).click();
        await page.getByRole('option', { name: 'Last 30 days' }).click();
        await expect.poll(() => asked.summary.length).toBe(reads + 1);
        await expect.poll(() => held.size).toBe(2);
        expect(await places()).toEqual(all);
        answer('summary');
        await expect(workspace(page)).toContainText('From one in 12 startups');
        await expect(workspace(page)).toContainText(/Since \d+ Dec/);
        await expect(workspace(page)).toContainText('5 failed');
        expect(await places()).toEqual(all);
        answer('startups');
        await expect(table(page, 'Startups')).not.toHaveAttribute('aria-busy', 'true');
        expect(await places()).toEqual(all);
      });

    for (const order of [
      ['trajectory', 'startups'],
      ['startups', 'trajectory'],
    ])
      test(`one that a link names stays where it is, with its ${order[0]} first`, async ({
        page,
      }) => {
        const gates = new Map(order.map((read) => [read, Promise.withResolvers<void>()]));
        const asked = new Set<string>();
        await watchShifts(page);
        await routeStartups(page, {}, (read) => {
          asked.add(read);
          return gates.get(read)?.promise ?? Promise.resolve();
        });
        await page.goto(`${PATH}?turn=ajob_2&startup=2`);
        const drawer = page.getByRole('dialog');
        await expect(drawer.getByRole('status')).toHaveText('Loading the startup…');
        await expect.poll(() => asked.size).toBe(2);
        await settled(drawer);
        for (const read of order) {
          await step(page, read);
          gates.get(read)!.resolve();
          // Long enough for what it brings to be drawn.
          await page.waitForTimeout(300);
        }
        await expect(drawer).toHaveAccessibleName('Startup · new sandbox');
        await expect(drawer.getByRole('table', { name: 'Where the time went' })).toBeVisible();
        await step(page, 'end');
        const shifts = await page.evaluate(() => window.layoutShifts);
        const total = shifts.reduce((sum, { value }) => sum + value, 0);
        expect(total, JSON.stringify(shifts, null, 1)).toBeLessThan(0.01);
      });

    test('its tables fit, and so does a startup in its drawer', async ({ page }) => {
      await routeStartups(page);
      await page.goto(PATH);
      await expect(names(page).first()).toBeVisible();
      await page.getByRole('button', { name: /^Show all \d+ stages$/ }).click();
      for (const name of ['Startups by path and agent', 'Stages', 'Startups'])
        expect(
          await table(page, name)
            .locator('xpath=..')
            .evaluate((box) => box.scrollWidth - box.clientWidth),
          name,
        ).toBe(0);
      expect(
        await workspace(page).evaluate((element) => element.scrollWidth - element.clientWidth),
      ).toBe(0);
      const row = table(page, 'Startups').locator('tbody tr').nth(1);
      if (touch) {
        expect((await row.boundingBox())!.height).toBeGreaterThanOrEqual(44);
        await row.tap();
      } else await row.getByRole('button').click();
      const drawer = page.getByRole('dialog', { name: 'Startup · new sandbox' });
      await expect(drawer.getByRole('table', { name: 'Where the time went' })).toBeVisible();
      await settled(drawer);
      expect(await drawer.evaluate((panel) => panel.scrollWidth - panel.clientWidth)).toBe(0);
      const link = (await drawer.getByRole('link', { name: 'ajob_2' }).boundingBox())!;
      if (touch) expect(link.height).toBeGreaterThanOrEqual(44);
      await drawer.getByRole('button', { name: 'Close' }).click();
      await expect(drawer).toHaveCount(0);
    });
  });
