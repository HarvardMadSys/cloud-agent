import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { settled } from './motion';
import { expect, test } from './network-change';

// The task page's main column with what sits beside and around it, as a
// browser lays it out. The column and the panes beside it are tracks of one
// grid, so opening a pane narrows the column's views instead of running them
// under the pane, where the Token stats card was once cut off mid-label.

const T0 = Date.parse('2026-10-17T00:00:05.000Z');

async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

async function configure(request: APIRequestContext, config: Record<string, unknown>) {
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
}

async function emit(request: APIRequestContext, data: Record<string, unknown>) {
  const response = await request.post('/__fixture/emit', { data });
  expect(response.ok()).toBe(true);
  return response.json();
}

async function box(locator: Locator) {
  const found = await locator.boundingBox();
  if (!found) throw new Error(`Not laid out: ${locator}`);
  return found;
}

/** Four requests of one conversation, the latest at 75% of a reported window. */
function contextView() {
  const requests = [42_000, 88_000, 121_000, 150_000].map((prompt_tokens, index) => ({
    index,
    job_id: 'source',
    turn_no: 1,
    attempt_id: 1,
    seq: index + 1,
    event_id: 100 + index,
    at: null,
    prompt_tokens,
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    uncached_input_tokens: prompt_tokens,
    output_tokens: 900,
    context_window: 200_000,
    model: 'fixture-model',
    delta_tokens: null,
    after_compaction: false,
    categories: [4000 * (index + 1), 30_000 * (index + 1)],
    step_ms: 4000,
    usage_id: `r${index}`,
  }));
  return {
    thread_id: 'thread-source',
    generated_at: '2026-10-17T00:00:00Z',
    capabilities: [],
    latest: { point: requests[3], window_share: 0.75, compacted_after: false, turn_active: false },
    peak: requests[3],
    turns: [],
    requests,
    compactions: [],
    largest_changes: [],
    coverage: {
      turns: 1,
      attempts: 1,
      attempts_observed: 1,
      main_requests: 4,
      subagent_requests: 0,
      compactions: 0,
      compactions_unknown_outcome: 0,
      points_omitted: 0,
      unparsed_raw: 0,
    },
    events: [],
    event_counts: { injection: 0, compaction: 0, prune: 0, model_switch: 0, mode: 0 },
    events_omitted: 0,
    event_capabilities: [],
    category_keys: ['user', 'tool_results'],
    tokens: {
      basis: 'chars_cjk_v1',
      recorded: [],
      recorded_total: 0,
      not_recorded: ['system_prompt', 'tool_schemas'],
      turns_read: 1,
      turns: 1,
      truncated: false,
      provider: {
        requests: 4,
        input_tokens: 401_000,
        cache_read_tokens: 0,
        cache_write_tokens: 0,
        output_tokens: 3600,
        output_unreported: 0,
        subagent_requests: 0,
        subagent_input_tokens: 0,
        subagent_output_tokens: 0,
        cache_hit: null,
      },
      reported_by: 'provider',
    },
  };
}

/** Where the run's time went: the Timing stats card's numbers, legend and strip. */
function timing() {
  const kinds = ['reasoning', 'text', 'toolarg', 'tools'];
  let at = T0;
  const segments = Array.from({ length: 40 }, (_, index) => {
    const ms = 1000 + (index % 5) * 700;
    at += ms;
    return { kind: kinds[index % 4], start_ms: at - ms, end_ms: at };
  });
  return {
    active_ms: 151_000,
    totals: { reasoning: 41_000, text: 20_000, toolarg: 9_000, tools: 61_000, unsplit: 20_000 },
    executions: 1,
    tool_calls: 46,
    tool_calls_unpaired: 0,
    blocks: {},
    segments,
    segments_merged: false,
  };
}

/** The reported totals behind the Token stats card. */
const STATS = {
  thread_id: 'thread-source',
  turns: 1,
  tool_calls: 46,
  failed_tool_calls: 0,
  wall_seconds: 168,
  model_seconds: 90,
  tool_seconds: 61,
  first_output_seconds: 4.2,
  input_tokens: 1_402_000,
  output_tokens: 23_400,
  cache_read_tokens: 1_210_000,
  cache_write_tokens: 0,
  uncached_input_tokens: 192_000,
  cache_hit_ratio: 0.86,
  output_tokens_per_second: 61.2,
  tokens_source: 'runtime',
  timing_source: 'events',
};

/** The Context view of `source`, with its dashboard's cards filled. */
async function routeContext(page: Page) {
  await page.route('**/api/v1/agent/jobs/source/thread/context**', (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/thread/context')) return route.fulfill({ json: contextView() });
    if (path.endsWith('/thread/context/timing')) return route.fulfill({ json: timing() });
    return route.fulfill({ status: 404, json: { detail: 'Not in this fixture' } });
  });
  await page.route('**/api/v1/agent/jobs/source/thread/stats', (route) =>
    route.fulfill({ json: STATS }),
  );
  await page.route('**/api/v1/agent/jobs/source/thread/files**', (route) =>
    route.fulfill({ status: 404, json: { detail: 'Not in this fixture' } }),
  );
}

/** How far anything in the transcript's column reaches past its right edge, in px. */
async function overflowPastColumn(page: Page) {
  return page.getByRole('region', { name: 'Task progress', exact: true }).evaluate((column) => {
    const edge = column.getBoundingClientRect().right;
    let reach = column.scrollWidth - column.clientWidth;
    for (const node of column.querySelectorAll('*')) {
      const rect = node.getBoundingClientRect();
      if (rect.width > 0) reach = Math.max(reach, rect.right - edge);
    }
    return reach;
  });
}

/** A settled run that recorded a plan of six steps, all done, and a reply. */
function plannedRun() {
  const plan = [
    'Read the logger module',
    'Add a JSON formatter',
    'Wire the formatter into setup',
    'Add tests for the formatter',
    'Update the README',
    'Run the test suite',
  ];
  const payloads: [string, Record<string, unknown>][] = [
    ['lifecycle', { phase: 'turn_started' }],
    [
      'tool_use',
      {
        id: 'plan-1',
        name: 'update_plan',
        input: { plan: plan.map((step) => ({ step, status: 'completed' })) },
      },
    ],
    ['tool_result', { tool_use_id: 'plan-1', content: 'Plan updated' }],
    ['message', { text: 'Structured logging is in place. All 48 tests pass.' }],
    ['lifecycle', { phase: 'turn_completed' }],
  ];
  return payloads.map(([event_type, payload], index) => ({
    id: index + 1,
    seq: index + 1,
    attempt_id: 1,
    job_id: 'source',
    turn_no: 1,
    event_type,
    payload,
    created_at: new Date(T0 + index * 2000).toISOString(),
  }));
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

for (const width of [1084, 1024]) {
  test.describe(`at ${width}x685`, () => {
    test.use({ viewport: { width, height: 685 } });

    test('Context narrows beside the Changes panel, and none of it runs under the panel', async ({
      page,
      request,
    }) => {
      await configure(request, {
        changes: { source: [{ code: ' M', path: 'src/logger.py' }] },
      });
      await routeContext(page);
      await page.goto('/source?view=context');
      const tokens = page.getByRole('heading', { name: 'Token stats' });
      await expect(tokens).toBeVisible();
      await expect(page.getByText('1.4M')).toBeVisible();
      const column = page.getByRole('region', { name: 'Task progress', exact: true });
      const wide = await box(column);

      await page.getByRole('button', { name: /^Changes/ }).click();
      const pane = page.locator('#job-workspace-pane');
      await expect(pane).toBeVisible();
      await settled(page.locator('body'));
      const narrow = await box(column);
      const beside = await box(pane);
      // The column gave the pane its width, and the two do not overlap.
      expect(narrow.width).toBeLessThan(wide.width - 300);
      expect(narrow.x + narrow.width).toBeLessThanOrEqual(beside.x);
      // Every card fits the narrowed column: the Token stats toggle is whole,
      // and the Timing stats legend and strip stay inside it.
      expect(await overflowPastColumn(page)).toBeLessThanOrEqual(0.5);
      for (const name of ['Reported', 'Estimated']) {
        const option = page.getByRole('button', { name, exact: true }).first();
        const found = await box(option);
        expect(found.x + found.width).toBeLessThanOrEqual(narrow.x + narrow.width);
      }
      await column.evaluate((node) => node.scrollBy(0, 400));
      expect(await overflowPastColumn(page)).toBeLessThanOrEqual(0.5);
    });
  });
}

test.describe('the to-dos and subagents pane', () => {
  test('beside the conversation it opens when asked, narrows the column, and starts closed on the next load', async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width: 1084, height: 685 });
    await configure(request, { threadEvents: { source: plannedRun() } });
    await page.goto('/source');
    const column = page.getByRole('region', { name: 'Task progress', exact: true });
    await expect(column).toContainText('All 48 tests pass.');
    // Nothing opens over the reply when the task loads.
    const pane = page.locator('#job-activity-window');
    await expect(pane).toHaveCount(0);
    const wide = await box(column);

    await page.getByRole('button', { name: 'Show to-dos' }).click();
    await expect(pane).toBeVisible();
    await expect(pane).toHaveAttribute('role', 'region');
    // The pane slides in, and the column slides aside.
    await settled(page.locator('body'));
    const narrow = await box(column);
    const beside = await box(pane);
    expect(narrow.width).toBeLessThan(wide.width - 250);
    expect(narrow.x + narrow.width).toBeLessThanOrEqual(beside.x);
    expect(await overflowPastColumn(page)).toBeLessThanOrEqual(0.5);

    await page.getByRole('button', { name: 'Close to-dos' }).click();
    await expect(pane).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Show to-dos' })).toBeFocused();

    // Each load starts with it closed, whatever the reader left it as.
    await page.getByRole('button', { name: 'Show to-dos' }).click();
    await expect(pane).toBeVisible();
    await page.reload();
    await expect(column).toContainText('All 48 tests pass.');
    await expect(pane).toHaveCount(0);
  });

  test('on a phone it is a sheet for this visit only', async ({ page, request }) => {
    await page.setViewportSize({ width: 404, height: 685 });
    await configure(request, { threadEvents: { source: plannedRun() } });
    await page.goto('/source');
    await expect(page.getByText('All 48 tests pass.')).toBeVisible();
    const sheet = page.getByRole('dialog', { name: 'To-dos pane' });
    await expect(sheet).toHaveCount(0);

    await page.getByRole('button', { name: 'Show to-dos' }).click();
    await expect(sheet).toBeVisible();
    await settled(sheet);
    const found = await box(sheet);
    expect(found.x).toBeGreaterThanOrEqual(0);
    expect(found.x + found.width).toBeLessThanOrEqual(404.5);
    await page.keyboard.press('Escape');
    await expect(sheet).toHaveCount(0);

    await page.getByRole('button', { name: 'Show to-dos' }).click();
    await expect(sheet).toBeVisible();
    await page.reload();
    await expect(page.getByText('All 48 tests pass.')).toBeVisible();
    await expect(sheet).toHaveCount(0);
  });
});

/** The run's measured time, which the status line gives as the task's. */
const MEASURED = {
  jobs: {
    source: {
      attempt_telemetry: [
        {
          attempt_id: 1,
          attempt_no: 1,
          continuity_mode: null,
          context_status: null,
          duration_ms: 168_000,
        },
      ],
    },
  },
};

test.describe('the status line on the composer', () => {
  test('gives the to-dos, the time and the tool calls once, on top of the box', async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width: 1084, height: 685 });
    await configure(request, { ...MEASURED, threadEvents: { source: plannedRun() } });
    await page.goto('/source');
    const todos = page.getByRole('button', { name: 'To-dos 6 of 6 done' });
    await expect(todos).toHaveText('To-dos6 of 6');
    // The list the page loads with is history, not news: nothing marks it.
    await expect(todos).not.toHaveAttribute('data-fresh');
    const totals = page.getByRole('group', { name: 'Task totals' });
    await expect(totals).toHaveText('Elapsed 2m 48s · 1 tool call');

    // One 28px line whose bottom edge is the box's top edge.
    const line = await box(todos.locator('xpath=..'));
    const card = await box(page.locator('.ui-composer'));
    expect(line.height).toBeCloseTo(28, 0);
    expect(Math.abs(line.y + line.height - card.y)).toBeLessThanOrEqual(1);
    // The figures are said once: no task line under the box, no run line in
    // the transcript, and the list's progress only on the line.
    const column = page.getByRole('region', { name: 'Task progress', exact: true });
    await expect(page.getByText(/^Task \d/)).toHaveCount(0);
    await expect(column.getByText('This run', { exact: true })).toHaveCount(0);
    await expect(column.getByText('2m 48s', { exact: true })).toHaveCount(0);

    await todos.click();
    await expect(todos).toHaveAttribute('aria-expanded', 'true');
    const pane = page.locator('#job-activity-window');
    await expect(pane).toBeVisible();
    // The list has one heading with its progress, and one mark per to-do.
    await expect(pane.getByText('6 of 6', { exact: true })).toBeVisible();
    await expect(pane.getByText('To-dos', { exact: true })).toHaveCount(0);
    const chips = pane.getByText('Completed', { exact: true });
    await expect(chips).toHaveCount(6);
    expect(
      await chips.evaluateAll(
        (nodes) => nodes.filter((node) => node.getBoundingClientRect().width > 1).length,
      ),
    ).toBe(0);
  });

  test('on a phone its first to-dos leave a following transcript at its end', async ({
    page,
    request,
  }) => {
    // A running turn whose reply is longer than the window, with no to-dos
    // yet, so the line takes no room until they come.
    await page.setViewportSize({ width: 404, height: 685 });
    const reply = Array.from({ length: 30 }, (_, index) => `Paragraph ${index + 1}.`).join('\n\n');
    const now = Date.now();
    const stored = [
      ['lifecycle', { phase: 'turn_started' }],
      ['message', { text: reply }],
    ].map(([event_type, payload], index) => ({
      id: index + 1,
      seq: index + 1,
      attempt_id: 1,
      job_id: 'source',
      turn_no: 1,
      event_type,
      payload,
      created_at: new Date(now - 30_000 + index * 1000).toISOString(),
    }));
    await configure(request, {
      jobs: {
        source: {
          state: 'running',
          conversation_state: 'running',
          current_attempt_id: 1,
          started_at: new Date(now - 60_000).toISOString(),
        },
      },
      threadEvents: { source: stored },
    });
    await page.goto('/source');
    const transcript = page.getByRole('region', { name: 'Task progress', exact: true });
    await expect(transcript).toContainText('Paragraph 30.');
    const fromEnd = () =>
      transcript.evaluate((node) => node.scrollHeight - node.clientHeight - node.scrollTop);
    await expect.poll(fromEnd).toBeLessThanOrEqual(1);
    expect(
      await transcript.evaluate((node) => node.scrollHeight - node.clientHeight),
    ).toBeGreaterThan(200);
    await expect(page.getByRole('button', { name: /^To-dos \d/ })).toHaveCount(0);

    await expect
      .poll(async () => (await emit(request, { job: 'source' })).streams)
      .toBeGreaterThan(0);
    const plan = ['Read the logger', 'Add a formatter', 'Run the tests'];
    await emit(request, {
      job: 'source',
      events: [
        {
          id: 3,
          seq: 3,
          attempt_id: 1,
          job_id: 'source',
          turn_no: 1,
          event_type: 'tool_use',
          payload: {
            id: 'plan-1',
            name: 'update_plan',
            input: { plan: plan.map((step) => ({ step, status: 'pending' })) },
          },
          created_at: new Date().toISOString(),
        },
      ],
    });
    const todos = page.getByRole('button', { name: 'To-dos 0 of 3 done' });
    await expect(todos).toBeVisible();
    // To-dos the agent records after the page has read the conversation are news.
    await expect(todos).toHaveAttribute('data-fresh', 'true');
    // The line took its 28px from the transcript's window, and the reader who
    // was following the end is still there, without waiting for more output.
    await page.evaluate(
      () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))),
    );
    expect(await fromEnd()).toBeLessThanOrEqual(1);
  });

  test('on a phone keeps the to-dos alone', async ({ page, request }) => {
    await page.setViewportSize({ width: 404, height: 685 });
    await configure(request, { ...MEASURED, threadEvents: { source: plannedRun() } });
    await page.goto('/source');
    const todos = page.getByRole('button', { name: 'To-dos 6 of 6 done' });
    await expect(todos).toBeVisible();
    await expect(page.getByRole('group', { name: 'Task totals' })).toBeHidden();
    const line = await box(todos.locator('xpath=..'));
    expect(line.height).toBeCloseTo(28, 0);
    expect(line.x + line.width).toBeLessThanOrEqual(404);
  });
});
