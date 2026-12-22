// How Admin's Activity and Measurements fill: nothing on screen moves when an answer arrives, and a
// long page of rows takes its full height with the first of them.
import { type Page, type Route } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

const now = Date.UTC(2026, 11, 20, 12);
const iso = (time: number) => new Date(time).toISOString();
const ROWS = 50;
const users = Array.from({ length: 6 }, (_, index) => ({
  id: `01JF8Z6Q3V0R5K7N2M4P6T8W${index}0`,
  email: `person${index}@example.com`,
  email_verified: true,
  status: 'active',
  is_admin: false,
  waitlist: { status: 'approved', version: 1 },
  created_at: iso(now - 30 * 86_400_000),
  identity: { user_name: `Person ${index}`, label: `person${index}@example.com` },
}));
const window7Days = { next_cursor: null, since: iso(now - 7 * 86_400_000), until: iso(now) };

const sessions = {
  ...window7Days,
  conversations: Array.from({ length: ROWS }, (_, index) => ({
    thread_id: `thread_${index}`,
    title: `Session ${index}`,
    user_id: users[index % users.length].id,
    repo: 'example/cloud-agent',
    created_at: iso(now - 7_200_000),
    last_activity_at: iso(now - index * 3_600_000),
    last_matching_turn_at: iso(now - index * 3_600_000),
    archived_at: null,
    deleted_at: null,
    state: 'succeeded',
    turn_count: 3,
    latest_job_id: `ajob_${index}`,
    latest_turn_no: 3,
    latest_turn_state: 'succeeded',
    latest_runtime: 'claude-code',
    latest_model: 'claude-sonnet-4-5-20250929',
  })),
};

const turns = {
  ...window7Days,
  runs: Array.from({ length: ROWS }, (_, index) => ({
    id: `ajob_${index}`,
    title: `Session ${index}`,
    thread_id: `thread_${index}`,
    turn_no: index + 1,
    user_id: users[index % users.length].id,
    repo: 'example/cloud-agent',
    runtime: 'claude-code',
    model: 'claude-sonnet-4-5-20250929',
    reasoning_effort: null,
    execution_profile: 'untrusted-kata-v1',
    state: 'succeeded',
    created_at: iso(now - index * 3_600_000),
    updated_at: iso(now - index * 3_600_000),
    hosts: ['runner-host-a'],
    physical_hosts: ['atlas'],
    tool_calls: index,
    resource_summary: null,
  })),
};

const OPERATIONS = ['attempt.startup', 'terminal.open', 'files.list', 'files.open'];
const summary = {
  groups: OPERATIONS.map((operation) => ({
    group: {
      operation,
      request_kind: operation,
      boundary_version: 1,
      coverage_scope: 'server_request',
      startup_path: null,
      runtime_id: null,
      runtime_version: null,
      execution_profile: null,
    },
    sample_count: 30,
    eligible_count: 30,
    incomplete_count: 0,
    failed_count: 0,
    p50_us: 2_500,
    p95_us: 9_000,
    min_us: 500,
    max_us: 20_000,
  })),
};
const measurements = {
  measurements: Array.from({ length: 5 }, (_, index) => ({
    measurement_id: `msm_${index}`,
    interaction_id: `msm_${index}`,
    job_id: 'ajob_1',
    thread_id: 'thread_1',
    host_id: 'host-a',
    operation: 'files.list',
    request_kind: 'files.list',
    coverage_scope: 'server_request',
    duration_us: 2_500,
    outcome: 'completed',
    collection_complete: true,
    startup_path: null,
    runtime_id: null,
    runtime_version: null,
    execution_profile: null,
    observed_at: iso(now),
    received_at: iso(now),
  })),
  count: 5,
  limit: 50,
  next_cursor: null,
};
const otherMeasurements = {
  ...measurements,
  measurements: measurements.measurements.map((sample) => ({
    ...sample,
    operation: 'terminal.open',
    request_kind: 'terminal.open',
  })),
};
const runs = {
  runs: [1, 0].map((index) => ({
    run_id: `prun-${index}`,
    target: { host: 'host-a' },
    created_at: iso(now - (1 - index) * 86_400_000),
  })),
};
const control = {
  revision: 3,
  configured: true,
  status: 'off',
  run: null,
  run_active: false,
  last_stopped_run: {
    run_id: 'prun-1',
    operations: OPERATIONS,
    target: null,
    expires_at: null,
    started_at: iso(now - 7_200_000),
    stopped_at: iso(now - 3_600_000),
    stop_reason: 'stopped',
    seconds_remaining: 0,
  },
  stored_samples: 0,
  sync_note: '',
  operations: { selectable: {} },
};

type Reply = object | ((route: Route) => Promise<void>);

async function asAdministrator(page: Page, replies: Record<string, Reply>) {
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
  await page.route('**/api/admin/agent/settings', (route) =>
    route.fulfill({
      json: {
        revision: 1,
        definitions: [],
        values: {},
        secret_configured: {},
        setup: { required: false, groups: [], bootstrap_missing: [] },
      },
    }),
  );
  await page.route('**/api/admin/agent/queue-status', (route) =>
    route.fulfill({ json: { alarm: '', queue: {}, checked_at: iso(now) } }),
  );
  await page.route('**/api/v1/admin/accounts/lookup?*', (route) => {
    const ids = new URL(route.request().url()).searchParams.getAll('id');
    return route.fulfill({ json: { accounts: users.filter(({ id }) => ids.includes(id)) } });
  });
  for (const [pattern, reply] of Object.entries(replies)) {
    await page.route(pattern, (route) =>
      typeof reply === 'function' ? reply(route) : route.fulfill({ json: reply }),
    );
  }
}

interface Watched {
  shift: number;
  /** The rows with their cells, the rows in the table and its height, at each change to it. */
  steps: { drawn: number; rows: number; height: number }[];
}

/** From before the app starts: how far what is on screen moves, and how the table fills. */
async function watch(page: Page, row: string) {
  await page.addInitScript((selector) => {
    const watched: Watched = { shift: 0, steps: [] };
    Object.assign(window, { watched });
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries())
        watched.shift += (entry as PerformanceEntry & { value: number }).value;
    }).observe({ type: 'layout-shift', buffered: true });
    new MutationObserver(() => {
      const table = document.querySelector(selector)?.closest('table');
      if (!table) return;
      const drawn = table.querySelectorAll(selector).length;
      if (drawn === watched.steps.at(-1)?.drawn) return;
      watched.steps.push({ drawn, rows: table.rows.length, height: table.offsetHeight });
    }).observe(document, { childList: true, subtree: true });
  }, row);
}

const watched = (page: Page) =>
  page.evaluate(() => (window as unknown as { watched: Watched }).watched);

test.afterEach(noUnknownCalls);

for (const { level, path, row, width } of [
  { level: 'Sessions', path: '/admin/activity', row: 'th a[title^="thread_"]', width: 1440 },
  // The agent and model are a third line of the session's cell.
  { level: 'Sessions', path: '/admin/activity', row: 'th a[title^="thread_"]', width: 1084 },
  // Scrolls sideways, with a strip beside the table for the button that scrolls it.
  { level: 'Turns', path: '/admin/activity?level=turns', row: 'th a[title^="ajob_"]', width: 1084 },
]) {
  test(`${level} at ${width}px draws a screenful first, in a table of its final height`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 685 });
    await watch(page, row);
    await asAdministrator(page, {
      '**/api/admin/agent/conversations?*': sessions,
      '**/api/admin/agent/runs?*': turns,
    });
    await page.goto(path);
    await expect(page.locator(row)).toHaveCount(ROWS);
    await expect(page.getByRole('link', { name: 'Person 5' }).last()).toBeAttached();

    const { shift, steps } = await watched(page);
    expect(steps[0].drawn).toBeLessThan(ROWS);
    expect(steps.at(-1)!.drawn).toBe(ROWS);
    expect(new Set(steps.map(({ rows }) => rows))).toEqual(new Set([ROWS + 1]));
    expect(new Set(steps.map(({ height }) => height)).size, JSON.stringify(steps)).toBe(1);
    expect(await page.locator('table').evaluate((table: HTMLElement) => table.offsetHeight)).toBe(
      steps[0].height,
    );
    expect(shift).toBeLessThan(0.01);
  });
}

test('one button walks through every column of the turns, and stays in view down the table', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1084, height: 685 });
  await asAdministrator(page, { '**/api/admin/agent/runs?*': turns });
  await page.goto('/admin/activity?level=turns');
  const table = page.getByRole('region', { name: 'Turns table' });
  await expect(table.getByRole('link', { name: 'Turn 1', exact: true })).toBeVisible();
  // The headings wholly in view, beside the turn, which stays there.
  const shown = () =>
    table.evaluate((box) => {
      const [turn, ...rest] = box.querySelectorAll('th[scope="col"]');
      const from = turn.getBoundingClientRect().right - 1;
      const to = box.getBoundingClientRect().right + 1;
      return rest
        .filter((cell) => {
          const { left, right } = cell.getBoundingClientRect();
          return left >= from && right <= to;
        })
        .map((cell) => cell.textContent!);
    });
  await page.locator('#agents-workspace').evaluate((element) => element.scrollTo(0, 900));
  const seen = new Set(await shown());
  const next = page.getByRole('button', { name: /^Show the (next|remaining) columns$/ });
  while (await next.isVisible()) {
    await expect(next).toBeInViewport({ ratio: 1 });
    const before = await table.evaluate((box) => box.scrollLeft);
    await next.click();
    await expect.poll(() => table.evaluate((box) => box.scrollLeft)).toBeGreaterThan(before);
    await table.evaluate(async (box) => {
      for (let last = -1; last !== box.scrollLeft; ) {
        last = box.scrollLeft;
        for (let frame = 0; frame < 5; frame += 1) await new Promise(requestAnimationFrame);
      }
    });
    for (const label of await shown()) seen.add(label);
  }
  expect([...seen]).toEqual([
    'User',
    'Status',
    'Agent / model',
    'Host',
    'Tool calls',
    'CPU',
    'Peak memory',
    'Resources',
    'Created',
  ]);
  await expect(page.getByRole('button', { name: 'Back to the first columns' })).toBeInViewport();
});

test('Measurements keeps its place as the runs, their timings and their samples arrive', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1084, height: 685 });
  await watch(page, 'tbody tr');
  let nameRuns = () => {};
  const runsNamed = new Promise<void>((resolve) => {
    nameRuns = resolve;
  });
  let summarize = () => {};
  const summarized = new Promise<void>((resolve) => {
    summarize = resolve;
  });
  await asAdministrator(page, {
    '**/api/admin/agent/profiling-control': control,
    '**/api/admin/agent/measurement-writer': { counts: {} },
    '**/api/admin/agent/measurements?*': measurements,
    '**/api/admin/agent/profiling-runs?*': async (route) => {
      await runsNamed;
      await route.fulfill({ json: runs });
    },
    '**/api/admin/agent/profiling-runs/*/summary': async (route) => {
      await summarized;
      await route.fulfill({ json: summary });
    },
  });
  await page.goto('/admin/measurements');
  await expect(page.getByText('last run stopped')).toBeVisible();
  nameRuns();
  const samples = page.getByRole('heading', { name: 'Samples' });
  await expect(page.getByRole('button', { name: 'File listing' }).first()).toBeVisible();
  const before = await samples.boundingBox();
  summarize();
  await expect(page.getByRole('rowheader', { name: 'Sandbox startup' })).toBeVisible();
  expect(await samples.boundingBox()).toEqual(before);
  expect((await watched(page)).shift).toBeLessThan(0.01);
});

const answerLast = (route: Route) =>
  route.fulfill({ json: route.request().url().includes('/summary') ? summary : measurements });
/** Found while it is hidden, too. */
const samplesSection = (page: Page) => page.locator('section[aria-labelledby="samples-heading"]');
const sections = (page: Page) => page.getByRole('navigation', { name: 'Admin sections' });

/**
 * Opens Measurements, leaves it, and opens it again with the list of runs held, up to when the run
 * read ahead has answered. The function returned lets the list of runs answer.
 */
async function secondVisit(
  page: Page,
  { list, last }: { list: Reply; last: (route: Route) => Promise<void> },
) {
  let hold: Promise<void> | null = null;
  let nameRuns = () => {};
  await asAdministrator(page, {
    '**/api/admin/agent/profiling-control': control,
    '**/api/admin/agent/measurement-writer': { counts: {} },
    // Every run but the last visit's newest one has samples of another operation, and so does the
    // read across every run, whose address has no query.
    '**/api/admin/agent/measurements*': (route) =>
      route.request().url().includes('run_id=prun-1')
        ? (hold ? last : answerLast)(route)
        : route.fulfill({ json: otherMeasurements }),
    '**/api/admin/agent/profiling-runs/*/summary': (route) =>
      route.request().url().includes('/prun-1/')
        ? (hold ? last : answerLast)(route)
        : route.fulfill({ json: summary }),
    '**/api/admin/agent/profiling-runs?*': async (route) => {
      if (!hold) return route.fulfill({ json: runs });
      await hold;
      await (typeof list === 'function' ? list(route) : route.fulfill({ json: list }));
    },
  });
  await page.goto('/admin/measurements');
  await expect(page.getByRole('button', { name: 'File listing' }).first()).toBeVisible();
  await sections(page).getByRole('link', { name: 'Audit log' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Audit log' })).toBeVisible();

  hold = new Promise<void>((resolve) => {
    nameRuns = resolve;
  });
  const readAhead = Promise.all([
    page.waitForResponse((response) => response.url().includes('/profiling-runs/prun-1/summary')),
    page.waitForResponse((response) => response.url().includes('/measurements?run_id=prun-1')),
  ]);
  await sections(page).getByRole('link', { name: 'Measurements' }).click();
  await readAhead;
  await expect(page.getByRole('heading', { level: 1, name: 'Measurements' })).toBeVisible();
  return () => nameRuns();
}

test('Measurements reads the last run beside the list of runs on a second visit', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1084, height: 685 });
  const nameRuns = await secondVisit(page, {
    list: runs,
    last: answerLast,
  });
  const sample = page.getByRole('button', { name: 'File listing' }).first();
  await expect(samplesSection(page)).toContainText('File listing');
  await expect(sample).toBeHidden();
  nameRuns();
  await expect(sample).toBeVisible();
});

const newer = { run_id: 'prun-2', target: { host: 'host-a' }, created_at: iso(now) };
const refuse = (status: number, detail: string) => (route: Route) =>
  route.fulfill({ status, json: { detail } });

for (const { when, list, last, ahead } of [
  {
    when: 'a newer run has started',
    list: { runs: [newer, ...runs.runs] },
    last: answerLast,
    ahead: 'File listing',
  },
  {
    when: 'the list of runs cannot be read',
    list: refuse(500, 'The list is away'),
    last: answerLast,
    ahead: 'File listing',
  },
  {
    when: 'the last run has been deleted',
    list: { runs: runs.runs.slice(1) },
    last: refuse(404, 'No such run'),
    ahead: 'No such run',
  },
]) {
  test(`Measurements never shows the run it read ahead when ${when}`, async ({ page }) => {
    await page.setViewportSize({ width: 1084, height: 685 });
    const nameRuns = await secondVisit(page, { list, last });
    // Until it has been drawn, hidden, it could not be shown by mistake.
    await expect(samplesSection(page)).toContainText(ahead);
    await page.evaluate(() => {
      const seen: { text: string; top: number }[] = [];
      Object.assign(window, { seen });
      // Runs after each change to the document and before the next frame, so no frame is missed.
      new MutationObserver(() => {
        const heading = document.getElementById('samples-heading');
        if (!heading?.checkVisibility()) return;
        const section = heading.closest('section')!;
        seen.push({ text: section.innerText, top: heading.getBoundingClientRect().top });
      }).observe(document, {
        attributes: true,
        characterData: true,
        childList: true,
        subtree: true,
      });
    });
    nameRuns();
    await expect(page.getByRole('button', { name: 'Terminal opening' }).first()).toBeVisible();
    const seen = await page.evaluate(
      () => (window as unknown as { seen: { text: string; top: number }[] }).seen,
    );
    expect(seen.at(-1)!.text).toContain('Terminal opening');
    expect(seen.filter(({ text }) => text.includes(ahead))).toEqual([]);
    // Nothing above the samples changes height once they are shown.
    expect(new Set(seen.map(({ top }) => top)).size, JSON.stringify(seen)).toBe(1);
  });
}
