import { type Locator, type Page } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { hintRoom } from './hintRoom';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';

const now = Date.UTC(2026, 11, 20, 12);
const iso = (time: number) => new Date(time).toISOString();
const ADA = '01JF8Z6Q3V0R5K7N2M4P6T8W9Y';
const VISITOR = 'a-very-long-account-identifier-for-a-visiting-researcher';
const MODEL = 'claude-sonnet-4-5-20250929';

const accounts = [
  {
    id: ADA,
    email: 'ada@example.com',
    email_verified: true,
    status: 'active',
    is_admin: false,
    waitlist: { status: 'approved', version: 1 },
    created_at: iso(now - 30 * 86_400_000),
    identity: { user_name: 'Ada Lovelace', label: 'ada@example.com' },
  },
];

function sessions(userId: string | null) {
  const rows = [ADA, VISITOR].map((owner, index) => ({
    thread_id: `thread_${index}`,
    title: index ? null : 'Fix the flaky scheduler test that times out under load',
    user_id: owner,
    repo: 'example/cloud-agent',
    project_name: null,
    project_repositories: [],
    created_at: iso(now - 7_200_000),
    last_activity_at: iso(now - 3_600_000),
    last_matching_turn_at: iso(now - 3_600_000),
    archived_at: null,
    deleted_at: null,
    state: 'idle',
    turn_count: 3,
    latest_job_id: `ajob_${index}`,
    latest_turn_no: 3,
    latest_turn_state: 'failed',
    latest_runtime: 'claude-code',
    latest_model: MODEL,
  }));
  return {
    conversations: rows.filter((row) => !userId || row.user_id === userId),
    next_cursor: null,
    since: iso(now - 7 * 86_400_000),
    until: iso(now),
  };
}

const run = {
  id: 'ajob_failed',
  title: null,
  thread_id: 'thread_0',
  turn_no: 1,
  user_id: ADA,
  repo: null,
  project_name: null,
  project_repositories: [],
  runtime: 'claude-code',
  model: MODEL,
  reasoning_effort: null,
  execution_profile: 'untrusted-kata-v1',
  state: 'failed',
  created_at: iso(now - 600_000),
  updated_at: iso(now - 540_000),
  hosts: ['runner-host-a'],
  physical_hosts: ['atlas'],
  tool_calls: 0,
  resource_summary: null,
};

const failedTurn = {
  run,
  attempts: [
    {
      attempt_id: 7,
      attempt_no: 1,
      host: 'runner-host-a',
      physical_host: 'atlas',
      status: 'finished',
      started_at: iso(now - 590_000),
      finished_at: iso(now - 540_000),
    },
  ],
  usage: {
    runtime: {
      source: 'runtime',
      input_tokens: null,
      output_tokens: null,
      cache_read_tokens: null,
    },
  },
  session_statistics: null,
  sandbox_id: 'sbx_4f2e',
  failure: { reason: 'agent_exited', exit_code: 137 },
};

async function asAdministrator(page: Page) {
  // Pages this spec opens only to leave.
  for (const pattern of ['**/api/admin/**', '**/api/v1/admin/**']) {
    await page.route(pattern, (route) =>
      route.fulfill({ status: 503, json: { detail: 'Not part of this test' } }),
    );
  }
  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({
      json: {
        id: 'browser-owner',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    }),
  );
  await new SettingsServer().route(page);
  await page.route('**/api/admin/agent/conversations?*', (route) =>
    route.fulfill({ json: sessions(new URL(route.request().url()).searchParams.get('user_id')) }),
  );
  await page.route('**/api/admin/agent/runs/counts?*', (route) => {
    const query = new URL(route.request().url()).searchParams;
    return route.fulfill({
      json: {
        since: query.get('since'),
        until: query.get('until'),
        step_hours: Number(query.get('step_hours')),
        counts: [
          { since: '2026-12-16T12:00:00Z', turns: 40, failed: 9 },
          { since: '2026-12-18T00:00:00Z', turns: 12, failed: 0 },
        ],
      },
    });
  });
  await page.route('**/api/v1/admin/accounts?*', (route) => {
    const q = new URL(route.request().url()).searchParams.get('q')?.toLowerCase() ?? '';
    const found = accounts.filter((account) =>
      [account.id, account.email, account.identity.user_name].some((value) =>
        value.toLowerCase().includes(q),
      ),
    );
    return route.fulfill({ json: { accounts: found, total: found.length } });
  });
  await page.route('**/api/v1/admin/accounts/lookup?*', (route) => {
    const ids = new URL(route.request().url()).searchParams.getAll('id');
    return route.fulfill({
      json: { accounts: accounts.filter((account) => ids.includes(account.id)) },
    });
  });
  await page.route('**/api/admin/agent/runs/ajob_failed', (route) =>
    route.fulfill({ json: failedTurn }),
  );
  await page.route('**/api/admin/agent/runs/ajob_failed/attempts/7/trajectory', (route) =>
    route.fulfill({
      json: {
        attempt_id: 7,
        attempt_no: 1,
        status: 'finished',
        continuity_mode: 'cold',
        context_status: 'live',
        duration_ms: 50_000,
        tool_time_ms: null,
        tool_timing_exact: false,
        spans: [],
        spans_cut: false,
        member_window: null,
      },
    }),
  );
  await page.route('**/api/admin/agent/measurements?*', (route) =>
    route.fulfill({
      json: { measurements: [], count: 0, limit: 1, next_cursor: null },
    }),
  );
}

test.beforeEach(async ({ page }) => {
  await asAdministrator(page);
});
test.afterEach(noUnknownCalls);

const tasks = (page: Page) => page.getByRole('table', { name: 'Tasks' });
const rows = (page: Page) => tasks(page).getByRole('rowheader');
const sideways = (page: Page) =>
  page.evaluate(() => {
    const { scrollWidth, clientWidth } = document.documentElement;
    return scrollWidth - clientWidth;
  });

/** The last cell has the row's menu, whose button reaches past the edge by its padding. */
async function fitsItsCells(table: Locator) {
  for (const cell of await table.locator(':is(th, td):not(:last-child):visible').all())
    expect(await cell.evaluate((box) => box.scrollWidth - box.clientWidth)).toBeLessThan(2);
}

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 760 }, isMobile: true, hasTouch: true });

  test('Activity has a finger’s room, type that does not zoom, and no sideways scroll', async ({
    page,
  }) => {
    await page.goto('/admin/activity');
    await expect(rows(page)).toHaveCount(2);
    await expect(tasks(page).getByRole('columnheader')).toHaveText([
      'Task',
      'Last active',
      'Actions',
    ]);
    await expect(rows(page).first().getByText('Failed')).toBeVisible();
    expect(await sideways(page)).toBe(0);
    const field = page.getByRole('searchbox', { name: 'User' });
    expect(await field.evaluate((element) => getComputedStyle(element).fontSize)).toBe('16px');
    // Not the task list's own, which lies under the page.
    const search = page.getByRole('main').locator('[data-search-field]');
    for (const control of [
      search,
      page.getByLabel('Period'),
      page.getByRole('button', { name: 'Filter' }),
      page.getByRole('button', { name: 'Refresh' }),
      page.getByRole('button', { name: 'Failed' }),
    ]) {
      const box = (await control.boundingBox())!;
      expect(box.height).toBeGreaterThanOrEqual(44);
      expect(box.width).toBeGreaterThanOrEqual(44);
      expect(box.x + box.width).toBeLessThanOrEqual(390);
    }
    // The search has a line of its own, wide enough to read an email in.
    expect((await search.boundingBox())!.width).toBeGreaterThan(300);
  });
});

for (const [from, to] of [
  ['/admin/sessions?days=30', '/admin/activity?days=30'],
  ['/admin/conversations?days=30&state=failed', '/admin/activity?days=30&state=failed'],
  ['/admin/activity?level=sandboxes', '/admin/sandboxes'],
])
  test(`${from} leads to ${to}`, async ({ page }) => {
    await page.route('**/api/admin/agent/sandboxes?*', (route) =>
      route.fulfill({
        json: { sandboxes: [], next_cursor: null, total_count: 0, observed_at: iso(now) },
      }),
    );
    await page.goto(from);
    await expect(page).toHaveURL(to);
  });

test('the Overview’s addresses show exactly the turns it counted', async ({ page }) => {
  const asked: URLSearchParams[] = [];
  await page.route('**/api/admin/agent/runs?*', (route) => {
    asked.push(new URL(route.request().url()).searchParams);
    return route.fulfill({
      json: { runs: [run], next_cursor: null, since: iso(now - 1), until: iso(now) },
    });
  });
  const turns = page.getByRole('table', { name: 'Turns' }).getByRole('rowheader');
  const [since, until] = [iso(now - 86_400_000), iso(now)];
  await page.goto(`/admin/activity?level=turns&since=${since}&until=${until}&state=failed`);
  await expect(turns).toHaveCount(1);
  expect(Object.fromEntries(asked.at(-1)!)).toEqual({ since, until, state: 'failed', limit: '50' });
  await expect(page.getByRole('button', { name: 'Failed', pressed: true })).toBeVisible();

  // What runs now has no window: a turn may have been running for days.
  await page.goto('/admin/activity?level=turns&state=running');
  await expect(turns).toHaveCount(1);
  const { state, ...window } = Object.fromEntries(asked.at(-1)!);
  expect(state).toBe('running');
  expect(Date.parse(window.until) - Date.parse(window.since)).toBe(365 * 86_400_000);
  await expect(page.getByLabel('Period')).toHaveText('Last year');
});

test('the period of an old window names both of its days', async ({ page }) => {
  await page.route('**/api/admin/agent/runs?*', (route) =>
    route.fulfill({ json: { runs: [], next_cursor: null, since: iso(now - 1), until: iso(now) } }),
  );
  await page.setViewportSize({ width: 390, height: 760 });
  const [since, until] = ['2020-12-20T00:00:00Z', '2020-12-29T00:00:00Z'];
  await page.goto(`/admin/activity?level=turns&since=${since}&until=${until}`);
  const days = page.getByLabel('Period').getByText('20 Dec 2020 to 28 Dec 2020');
  await expect(days).toBeVisible();
  expect(await days.evaluate((text) => text.scrollWidth - text.clientWidth)).toBe(0);
});

test('Back from a turn is at its row again, in a list of several pages', async ({ page }) => {
  // The row opened is on the fourth page.
  const all = Array.from({ length: 200 }, (_, at) => ({
    ...run,
    id: at === 170 ? run.id : `ajob_${at}`,
    title: `Turn of task ${at}`,
  }));
  await page.route('**/api/admin/agent/runs?*', (route) => {
    const from = Number(new URL(route.request().url()).searchParams.get('cursor') ?? 0);
    return route.fulfill({
      json: {
        runs: all.slice(from, from + 50),
        next_cursor: from + 50 < all.length ? String(from + 50) : null,
        since: iso(now - 7 * 86_400_000),
        until: iso(now),
      },
    });
  });
  const turns = page.getByRole('table', { name: 'Turns' }).getByRole('rowheader');
  await page.goto('/admin/activity?level=turns&days=7&state=failed');
  for (const count of [100, 150, 200]) {
    await page.getByRole('button', { name: 'Show more turns' }).click();
    await expect(turns).toHaveCount(count);
  }
  const opened = page.getByRole('link', { name: 'Turn of task 170' });
  await opened.scrollIntoViewIfNeeded();
  const before = (await opened.boundingBox())!.y;
  await opened.click();
  await expect(page.getByRole('heading', { level: 1, name: 'Turn 1' })).toBeVisible();

  const again = page.waitForResponse((answer) => answer.url().includes('cursor=150'));
  await page.goBack();
  await expect(opened).toBeFocused();
  expect(Math.abs((await opened.boundingBox())!.y - before)).toBeLessThan(2);
  await again;
  await expect(turns).toHaveCount(200);
  await expect(opened).toBeFocused();
  expect(Math.abs((await opened.boundingBox())!.y - before)).toBeLessThan(2);
  // `j` goes on from there.
  await page.keyboard.press('j');
  await expect(page.getByRole('link', { name: 'Turn of task 171' })).toBeFocused();
});

test.describe('beside the task list at 1,100px', () => {
  test.use({ viewport: { width: 1100, height: 760 } });

  test('Activity finds a user by name, and the search stays ready for another', async ({
    page,
  }) => {
    await page.goto('/admin/activity');
    await expect(rows(page)).toHaveCount(2);
    await page.keyboard.press('/');
    const field = page.locator('[data-search-field] input');
    await expect(field).toBeFocused();
    await field.fill('lovelace');
    await expect(
      page.getByRole('option', { name: 'Ada Lovelace · ada@example.com' }),
    ).toBeVisible();
    await field.press('ArrowDown');
    await field.press('Enter');

    const remove = page.getByRole('button', { name: /^Remove.*User/ });
    await expect(remove).toBeVisible();
    await expect(field).toHaveValue('');
    await expect(page).toHaveURL(new RegExp(`user_id=${ADA}`));
    await expect(rows(page)).toHaveCount(1);
    await remove.press('Enter');
    await expect(page).not.toHaveURL(/user_id=/);
    await expect(rows(page)).toHaveCount(2);

    await field.fill('ada@');
    await field.press('Enter');
    await expect(page).toHaveURL(new RegExp(`user_id=${ADA}`));
    await expect(rows(page)).toHaveCount(1);
  });

  test('Activity is held to a user of its rows, within the page', async ({ page }) => {
    await page.goto('/admin/activity');
    await expect(rows(page)).toHaveCount(2);
    await page.getByRole('button', { name: 'Filter' }).click();
    const panel = page.getByRole('dialog', { name: 'Filter' });
    await panel.getByLabel('User').click();
    await page.getByRole('option', { name: VISITOR }).click();
    await expect(page).toHaveURL(new RegExp(`user_id=${VISITOR}`));
    await expect(rows(page)).toHaveCount(1);
    expect(await sideways(page)).toBe(0);
    await fitsItsCells(tasks(page));
  });

  test('an email with room for only a few letters is left out, and the card has it', async ({
    page,
  }) => {
    await page.goto('/admin/activity');
    // The email stays in the link's name, for a screen reader.
    const link = tasks(page).getByRole('link', { name: 'Ada Lovelace ada@example.com' });
    await expect(link).toBeVisible();
    const email = () =>
      link.evaluate((element) => {
        const [name, contact] = element.children;
        const box = contact.getBoundingClientRect();
        const text = contact.firstElementChild!.getBoundingClientRect();
        return {
          sizes: [name, contact].map((part) => getComputedStyle(part).fontSize),
          drawn: text.top < box.bottom && text.width > 0,
        };
      });
    expect(await email()).toEqual({ sizes: ['14px', '12px'], drawn: false });
    await link.focus();
    await expect(page.getByRole('group', { name: 'About Ada Lovelace' })).toContainText(
      'ada@example.com',
    );
    // With room for all of it, it is drawn again.
    await link.evaluate((element) => {
      element.closest('td')!.style.minWidth = '24rem';
      element.closest('td')!.style.maxWidth = 'none';
      element.closest('table')!.style.tableLayout = 'auto';
    });
    await expect.poll(async () => (await email()).drawn).toBe(true);
  });

  test('a failed turn says why, links its people and places, and names its server', async ({
    page,
  }) => {
    await page.goto('/admin/runs/ajob_failed');
    const failure = page.getByRole('group', { name: 'Why it failed' });
    await expect(failure).toContainText(
      'The agent exited before it finished the turn. It exited with code 137',
    );
    await expect(page.getByRole('link', { name: 'ada@example.com' })).toHaveAttribute(
      'href',
      `/admin/users/${ADA}`,
    );
    await expect(page.getByRole('link', { name: 'sbx_4f2e' })).toHaveAttribute(
      'href',
      '/admin/sandboxes/sbx_4f2e',
    );
    const server = page.getByRole('link', { name: 'atlas' });
    await expect(server).toHaveAttribute('title', 'atlas · host ID runner-host-a');
    await expect(page.getByText('runner-host-a')).toHaveCount(0);
    await expect(
      page.getByText('The turn recorded no agent activity to estimate its other figures from.'),
    ).toBeVisible();
  });
});

test('a turn that waits says why in one line, and leads to what it waits for', async ({ page }) => {
  const full = {
    cause: 'server_full',
    said_of: 'only',
    host: 'runner-host-a',
    physical_host: 'atlas',
    slots_used: 8,
    slots: 8,
  };
  let wait: Record<string, unknown> | null = full;
  await page.route('**/api/admin/agent/runs/ajob_failed', (route) =>
    route.fulfill({
      json: {
        ...failedTurn,
        run: { ...run, state: wait ? 'queued' : 'running' },
        attempts: [],
        failure: null,
        wait,
      },
    }),
  );
  await page.goto('/admin/runs/ajob_failed');
  const line = page.getByRole('group', { name: 'Why it waits' });
  await expect(line).toHaveText(
    'Only atlas can run this turn, and it is full, with 8 of 8 places taken.',
  );
  await expect(line.getByRole('link')).toHaveAttribute('href', '/admin/servers/runner-host-a');

  wait = { cause: 'earlier_turn', earlier: { id: 'ajob_2', turn_no: 2, state: 'running' } };
  await page.getByRole('button', { name: 'Refresh turn' }).click();
  await expect(line).toHaveText('Turn 2 of this task is still running.');
  await expect(line.getByRole('link')).toHaveAttribute('href', '/admin/runs/ajob_2');

  // A name that breaks nowhere, on the narrowest phone.
  const long = 'atlas'.repeat(12);
  wait = { ...full, said_of: 'nearest', physical_host: long };
  await page.getByRole('button', { name: 'Refresh turn' }).click();
  await expect(line).toHaveText(
    `No server can take this turn now. The nearest is ${long}, which is full, with 8 of 8 places taken.`,
  );
  await page.setViewportSize({ width: 360, height: 760 });
  expect(await sideways(page)).toBe(0);
  const { x, width } = (await line.boundingBox())!;
  expect(x + width).toBeLessThanOrEqual(360);

  wait = null;
  await page.getByRole('button', { name: 'Refresh turn' }).click();
  await expect(line).toHaveCount(0);
});

/** The first task's turns, newest first; the oldest ran in the task it was forked from. */
function taskOfTurns() {
  return {
    conversation: sessions(ADA).conversations[0],
    turns: [3, 2, 1].map((turn_no) => ({
      ...run,
      id: turn_no === 2 ? run.id : `ajob_${turn_no}`,
      turn_no,
      state: turn_no === 2 ? 'failed' : 'succeeded',
      fork_source_job_id: turn_no === 1 ? 'ajob_original' : null,
      matches_filters: true,
    })),
    next_cursor: null,
  };
}

test('the page of a task says the same of its newest turn', async ({ page }) => {
  const { turns, ...task } = taskOfTurns();
  await page.route('**/api/admin/agent/conversations/thread_0', (route) =>
    route.fulfill({
      json: {
        ...task,
        turns: [{ ...turns[0], state: 'queued' }, ...turns.slice(1)],
        wait: {
          cause: 'server_offline',
          said_of: 'only',
          host: 'runner-host-a',
          physical_host: 'atlas',
        },
      },
    }),
  );
  await page.goto('/admin/sessions/thread_0');
  const line = page.getByRole('group', { name: 'Why it waits' });
  await expect(line).toHaveText('Turn 3 waits. Only atlas can run this turn, and it is offline.');
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 800 });
    expect(await sideways(page)).toBe(0);
    const { x, y, height } = (await line.boundingBox())!;
    const title = (await page.getByRole('heading', { level: 1 }).boundingBox())!;
    const facts = (await page.getByText('Repository', { exact: true }).boundingBox())!;
    expect(x).toBe(title.x);
    expect(y).toBeGreaterThan(title.y + title.height);
    expect(y + height).toBeLessThan(facts.y);
  }
  await expect(line.getByRole('link', { name: 'Turn 3' })).toHaveAttribute(
    'href',
    '/admin/runs/ajob_3',
  );
});

for (const phone of [false, true])
  test.describe(phone ? 'the pages behind it on a phone' : 'the pages behind it', () => {
    test.use(
      phone ? { viewport: { width: 390, height: 760 }, isMobile: true, hasTouch: true } : {},
    );

    test('lead from a task to its turns, from turn to turn, and back', async ({ page }) => {
      await page.route('**/api/admin/agent/conversations/thread_0', (route) =>
        route.fulfill({ json: taskOfTurns() }),
      );
      await page.route('**/api/admin/agent/runs/ajob_failed', (route) =>
        route.fulfill({
          json: {
            ...failedTurn,
            run: { ...run, title: taskOfTurns().conversation.title, turn_no: 2 },
          },
        }),
      );
      const turns = page.getByRole('table', { name: 'Turns' });
      // Opened by its address, the turn is there before the steps are, and they push nothing down.
      const { promise: held, resolve: answer } = Promise.withResolvers<void>();
      await page.route('**/api/admin/agent/conversations/thread_0', async (route) => {
        await held;
        await route.fallback();
      });
      await page.goto('/admin/runs/ajob_failed');
      const figure = page.getByText('Time taken');
      await expect(figure).toBeVisible();
      const place = await figure.boundingBox();
      answer();
      await expect(page.getByRole('navigation', { name: 'Turns of this task' })).toBeVisible();
      expect(await figure.boundingBox()).toEqual(place);

      await page.goto('/admin/sessions/thread_0');
      await expect(turns.getByRole('rowheader')).toHaveCount(3);
      const original = turns.getByRole('link', { name: 'Ran in the original task' });
      await expect(original).toHaveAttribute('href', '/admin/runs/ajob_original');
      if (phone) expect((await original.boundingBox())!.height).toBeGreaterThanOrEqual(44);
      expect(await sideways(page)).toBe(0);

      await turns.getByRole('link', { name: 'Turn 2' }).click();
      await expect(page.getByRole('heading', { level: 1, name: 'Turn 2' })).toBeVisible();
      const steps = page.getByRole('navigation', { name: 'Turns of this task' });
      await expect(steps).toContainText('2 of 3');
      await expect(steps.getByRole('link', { name: 'Previous turn' })).toHaveAttribute(
        'href',
        '/admin/runs/ajob_1',
      );
      const next = steps.getByRole('link', { name: 'Next turn' });
      await expect(next).toHaveAttribute('href', '/admin/runs/ajob_3');
      const box = (await next.boundingBox())!;
      if (phone) expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(44);
      expect(await sideways(page)).toBe(0);
      await page
        .getByRole('link', { name: 'Fix the flaky scheduler test that times out under load' })
        .click();
      await expect(turns).toBeVisible();
    });
  });

test.describe('beside the task list at 1,280px', () => {
  test.use({ viewport: { width: 1280, height: 720 } });

  test('the Sandboxes search shows its whole hint, and its row stays within the page', async ({
    page,
  }) => {
    await page.route('**/api/admin/agent/sandboxes?*', (route) =>
      route.fulfill({
        json: { sandboxes: [], next_cursor: null, total_count: 0, observed_at: iso(now) },
      }),
    );
    await page.goto('/admin/sandboxes');
    const search = page.getByRole('searchbox', { name: 'Search sandboxes' });
    expect(await hintRoom(search)).toBeGreaterThanOrEqual(0);
    // The row the field stands in, around its frame and its label.
    const row = search.locator('xpath=ancestor::div[2]');
    expect(await row.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
  });
});

const WEEK = `since=${iso(now - 7 * 86_400_000)}&until=${iso(now)}`;

/** Answers the turns of whatever window is asked for, and keeps what was asked. */
async function serveTurns(page: Page, turn: object = run) {
  const asked: URLSearchParams[] = [];
  await page.route('**/api/admin/agent/runs?*', (route) => {
    const query = new URL(route.request().url()).searchParams;
    asked.push(query);
    return route.fulfill({
      json: {
        runs: [turn],
        next_cursor: null,
        since: query.get('since'),
        until: query.get('until'),
      },
    });
  });
  return asked;
}

const METRIC = { status: 'available', reason_codes: [] };
const USED = {
  state: 'final',
  observed_through_ms: 130_000,
  cpu_usec: 1_482_300_000,
  cpu: METRIC,
  memory_peak_bytes: 3_650_722_201,
  memory: METRIC,
  storage_io: METRIC,
};

for (const [width, wide] of [
  [1440, true],
  [1210, true],
  [1180, false],
  [390, false],
] as const)
  test(`what each turn used is ${wide ? 'in' : 'not in'} the list at ${width} px, and its menu is`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    // The widest age is a day with its year.
    const old = { ...run, created_at: '2020-12-20T12:00:00Z' };
    await serveTurns(page, { ...old, resource_summary: USED });
    await page.goto(`/admin/activity?level=turns&${WEEK}`);
    const table = page.getByRole('table', { name: 'Turns' });
    await expect(table.getByRole('rowheader')).toHaveCount(1);
    await expect(table.getByText('1482 CPU-s')).toBeVisible({ visible: wide });
    await expect(table.getByText('3.4 GiB')).toBeVisible({ visible: wide });
    await fitsItsCells(table);
    // Two lines, so neither a figure nor a name is broken.
    const row = table.getByRole('row').filter({ has: page.getByRole('rowheader') });
    if (wide) expect((await row.boundingBox())!.height).toBeLessThan(62);
    expect(await sideways(page)).toBe(0);

    await page.getByRole('button', { name: 'Actions for Untitled' }).click();
    await page.getByRole('menuitem', { name: 'Show only this server' }).click();
    await expect(page).toHaveURL(/host=runner-host-a/);
    await expect(page.getByRole('button', { name: 'Actions for Untitled' })).toBeFocused();
    await page.keyboard.press('Enter');
    await page.getByRole('menuitem', { name: 'Open task' }).click();
    await expect(page).toHaveURL(/\/admin\/sessions\/thread_0\?.*host=runner-host-a/);
  });

test('hours pressed in the chart hold the turns, and an address keeps them', async ({ page }) => {
  // In another year the chart names the year too.
  await page.clock.setFixedTime(now);
  const asked = await serveTurns(page);
  await page.goto(`/admin/activity?level=turns&${WEEK}`);
  const column = page.getByRole('option', {
    name: '16 Dec, 12:00 to 18:00 UTC, 40 turns, 9 failed',
  });
  // The keyboard starts at the latest hours.
  await page.getByRole('listbox', { name: 'Turns by time created' }).focus();
  await expect(page.getByRole('option').last()).toHaveAttribute('data-at', 'true');
  await column.click();
  await expect(column).toHaveAttribute('aria-selected', 'true');
  await expect.poll(() => asked.at(-1)!.get('since')).toBe('2026-12-16T12:00:00.000Z');
  expect(asked.at(-1)!.get('until')).toBe('2026-12-16T18:00:00.000Z');
  await page.reload();
  await expect(column).toHaveAttribute('aria-selected', 'true');
  await page.getByRole('button', { name: /^Remove .*Created/i }).click();
  await expect(column).toHaveAttribute('aria-selected', 'false');
  await expect.poll(() => asked.at(-1)!.get('since')).toBe(iso(now - 7 * 86_400_000));
});

test('nothing moves as the counts arrive', async ({ page }) => {
  await serveTurns(page);
  const { promise: held, resolve: answer } = Promise.withResolvers<void>();
  await page.route('**/api/admin/agent/runs/counts?*', async (route) => {
    await held;
    return route.fallback();
  });
  await page.goto(`/admin/activity?level=turns&${WEEK}`);
  const table = page.getByRole('table', { name: 'Turns' });
  await expect(table.getByRole('rowheader')).toHaveCount(1);
  const before = (await table.boundingBox())!.y;
  answer();
  await expect(page.getByRole('option').first()).toBeVisible();
  expect((await table.boundingBox())!.y).toBe(before);
});

test.describe('the chart on a phone', () => {
  test.use({ viewport: { width: 390, height: 760 }, isMobile: true, hasTouch: true });

  test('has columns that a finger can press, and no sideways scroll', async ({ page }) => {
    await serveTurns(page);
    await page.goto(`/admin/activity?level=turns&${WEEK}`);
    const columns = page.getByRole('option');
    await expect(columns).toHaveCount(14);
    const { width, height } = (await columns.nth(5).boundingBox())!;
    expect(width).toBeGreaterThanOrEqual(24);
    expect(height).toBeGreaterThanOrEqual(44);
    await columns.nth(6).tap();
    await expect(columns.nth(6)).toHaveAttribute('aria-selected', 'true');
    // Nothing but the pressed column is marked, though the press focused the chart.
    await expect(page.locator('[role="option"][data-at]')).toHaveCount(0);
    const [hours] = (await columns.nth(6).getAttribute('aria-label'))!.split(' UTC');
    await expect(page.getByRole('region', { name: 'By time created' })).toContainText(hours);
    expect(await sideways(page)).toBe(0);
  });
});
