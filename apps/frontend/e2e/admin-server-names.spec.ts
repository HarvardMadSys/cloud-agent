import type { Page } from '@playwright/test';
import { answerTo } from './adminPages';
import { routeAdmin } from './adminTabFixtures';
import { expect, test } from './network-change';

const SHORT = 'oak-0001';
const USUAL = 'example-borealis';
const LONG = 'example-borealis-rack-1-north-side-gpu-7';
const NAMES = [SHORT, USUAL, LONG];

type Rows = Record<string, unknown>[];
const { sandboxes } = answerTo('sandboxes', 'many') as { sandboxes: Rows };

const measured = (cpu: number | null, memory: number | null) => ({
  cpu_usec: cpu,
  memory_peak_bytes: memory,
  state: 'final',
  observed_through_ms: 1_000,
  cpu: { status: cpu === null ? 'unavailable' : 'available', reason_codes: [] },
  memory: { status: memory === null ? 'unavailable' : 'available', reason_codes: [] },
  storage_io: { status: 'available', reason_codes: [] },
  attempts_measured: 1,
  attempts_total: 1,
});
const USED = [measured(null, 2 ** 30), measured(123_457_000_000, null), null];

const turn = (name: string, index: number, user_id = sandboxes[index].user_id) => ({
  id: `ajob_${name}`,
  title: `Task ${index}`,
  thread_id: `thread_${name}`,
  turn_no: 1,
  user_id,
  repo: null,
  project_name: null,
  project_repositories: [],
  runtime: 'claude-code',
  model: 'claude-sonnet-4-5-20250929',
  reasoning_effort: null,
  execution_profile: 'untrusted-kata-v1',
  state: 'running',
  created_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
  hosts: [name],
  physical_hosts: [name],
  tool_calls: 12,
  resource_summary: USED[index],
});

const task = (name: string, index: number, user_id = sandboxes[index].user_id) => ({
  ...turn(name, index, user_id),
  last_activity_at: new Date().toISOString(),
  last_matching_turn_at: new Date().toISOString(),
  archived_at: null,
  deleted_at: null,
  turn_count: 3,
  latest_turn_state: 'succeeded',
  latest_runtime: 'claude-code',
  latest_model: 'claude-sonnet-4-5-20250929',
});

/** With `owners`, the rows are of accounts that no other read of the console has. */
async function serve(page: Page, owners?: string[]) {
  await routeAdmin(page);
  const rows = NAMES.map((host, index) => ({
    ...sandboxes[index],
    ...(owners && { user_id: owners[index] }),
    id: `sbx-${index}`,
    host,
  }));
  await page.route(/\/api\/admin\/agent\/sandboxes(\?.*)?$/, (route) =>
    route.fulfill({
      json: { ...(answerTo('sandboxes', 'few') as object), sandboxes: rows, total_count: 3 },
    }),
  );
  await page.route(/\/api\/admin\/agent\/(runs|conversations)\?/, (route) => {
    const query = new URL(route.request().url()).searchParams;
    const range = { since: query.get('since'), until: query.get('until') };
    const runs = NAMES.map((name, index) => turn(name, index, owners?.[index]));
    const conversations = NAMES.map((name, index) => task(name, index, owners?.[index]));
    return route.fulfill({ json: { runs, conversations, next_cursor: null, ...range } });
  });
}

/** Which names are shown whole. */
const shown = (page: Page) =>
  page.getByRole('table').evaluate((table, names) => {
    const all = [...table.querySelectorAll<HTMLElement>('[title]')];
    return names.map((name) => {
      const it = all.find((each) => each.textContent === name && each.offsetParent !== null);
      if (!it) return 'folded away';
      const whole = it.scrollWidth <= it.clientWidth && it.scrollHeight <= it.clientHeight;
      return whole ? 'whole' : 'cut';
    });
  }, NAMES);

/** On how many lines the text stands that a cell or one of its lines begins with. */
const linesOf = (page: Page, text: string) =>
  page
    .getByRole('table')
    .getByText(new RegExp(`^${text}`))
    .evaluate((it) => {
      const range = document.createRange();
      range.selectNodeContents(it.firstChild!);
      return new Set([...range.getClientRects()].map(({ top }) => Math.round(top))).size;
    });

for (const [list, path, folds] of [
  ['sandboxes', '/admin/sandboxes', false],
  ['turns', '/admin/activity?level=turns', true],
] as const)
  for (const width of [1440, 1280, 1024])
    test(`the list of ${list} shows a server by its whole name, ${width} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await serve(page);
      await page.goto(path);
      await expect(page.getByRole('row')).toHaveCount(NAMES.length + 1);
      const narrow = folds && width === 1024;
      expect(await shown(page)).toEqual(NAMES.map(() => (narrow ? 'folded away' : 'whole')));
      if (width === 1024) return;
      const user = page.getByRole('table').getByText('Researcher 0', { exact: true });
      expect(await user.evaluate((it) => it.scrollWidth <= it.clientWidth)).toBe(true);
    });

test('the list of turns has what a turn used on a line each', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await serve(page);
  await page.goto('/admin/activity?level=turns');
  await expect(page.getByRole('row')).toHaveCount(NAMES.length + 1);
  for (const text of ['CPU unavailable', '1 GiB', '123457 CPU-s'])
    expect(await linesOf(page, text), text).toBe(1);
});

/**
 * The rows are of these people, whom no other read of the console has. They are read once what
 * this returns is called.
 */
async function servePeople(page: Page, people: { user_name: string | null; label?: string }[]) {
  const ids = people.map((_, index) => `usr_listed_${index}`);
  await serve(page, ids);
  const [someone] = (answerTo('accounts', 'few') as { accounts: Rows }).accounts;
  const accounts = people.map((person, index) => ({
    ...someone,
    id: ids[index],
    identity: { ...(someone.identity as object), label: `person-${index}@example.org`, ...person },
  }));
  let answer = () => {};
  const held = new Promise<void>((resolve) => (answer = resolve));
  await page.route(/\/v1\/admin\/accounts\/lookup\?/, async (route) => {
    await held;
    await route.fulfill({ json: { accounts } });
  });
  return answer;
}

/** How high each row of the list is, once it has rows. */
async function heights(page: Page) {
  const table = page.getByRole('table');
  await expect(table.getByRole('rowheader')).not.toHaveCount(0);
  return table
    .getByRole('row')
    .evaluateAll((rows) => rows.map((row) => row.getBoundingClientRect().height));
}

const PEOPLE = ['Ben Carter', 'Deniz Aydın', 'Christopher Whitfield'];
const LONG_NAMES = [
  'a.very.long.address.of.a.researcher.in.the.laboratory@computation.example.org',
  'Wolfeschlegelsteinhausenbergerdorff',
];

for (const [list, path] of [
  ['sandboxes', '/admin/sandboxes'],
  ['turns', '/admin/activity?level=turns'],
  ['tasks', '/admin/activity'],
] as const) {
  test(`a narrow list of ${list} has every person by the whole name, and no row grows for it`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1024, height: 900 });
    const answer = await servePeople(
      page,
      PEOPLE.map((user_name) => ({ user_name })),
    );
    await page.goto(path);
    const before = await heights(page);
    answer();
    for (const name of PEOPLE) {
      const words = page.getByRole('table').getByText(name, { exact: true }).first();
      await expect(words).toBeVisible();
      expect(await words.evaluate((it) => it.scrollWidth <= it.clientWidth), name).toBe(true);
    }
    expect(await heights(page)).toEqual(before);
  });

  test(`a very long name in a narrow list of ${list} ends after two lines, and its card has the whole`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1024, height: 900 });
    const [email, user_name] = LONG_NAMES;
    const people = [{ user_name: null, label: email }, { user_name }, { user_name: PEOPLE[0] }];
    const answer = await servePeople(page, people);
    await page.goto(path);
    const before = await heights(page);
    answer();
    for (const name of LONG_NAMES) {
      const words = page.getByRole('table').getByText(name, { exact: true }).first();
      await expect(words).toBeVisible();
      expect(await words.evaluate((it) => it.scrollHeight > it.clientHeight), name).toBe(true);
      const card = page.locator('[data-account-card]');
      await words.hover();
      await expect(card).toContainText(name);
      await page.mouse.move(0, 0);
      await expect(card).toBeHidden();
      await words.locator('xpath=ancestor::a').focus();
      await expect(card).toContainText(name);
      await page.keyboard.press('Escape');
      await expect(card).toBeHidden();
    }
    expect(await heights(page)).toEqual(before);
  });
}

test('a narrow list of sandboxes has the share of the memory without its bar', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await serve(page);
  await page.goto('/admin/sandboxes');
  await expect(page.getByRole('row')).toHaveCount(NAMES.length + 1);
  const memory = page.getByTitle(/iB of .*iB$/).first();
  const bar = memory.locator('[aria-hidden="true"]');
  await expect(bar).toBeVisible();
  await page.setViewportSize({ width: 1024, height: 900 });
  await expect(bar).toBeHidden();
  await expect(memory).toContainText('%');
});
