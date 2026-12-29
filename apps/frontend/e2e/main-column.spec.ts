import { type Page } from '@playwright/test';
import { ago, box, configure, emitRecords, messageBox, noUnknownCalls } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';
import { at, attempt, call, happened, opens, text } from './turns';

const T0 = Date.parse('2026-10-17T00:00:05.000Z');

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
    latest: { point: requests[3], compacted_after: false, turn_active: false },
    peak: requests[3],
    turns: [],
    requests,
    compactions: [],
    coverage: {
      attempts_observed: 1,
      main_requests: 4,
      subagent_requests: 0,
    },
    events: [],
    event_counts: { injection: 0, compaction: 0, prune: 0, model_switch: 0, mode: 0 },
    events_omitted: 0,
    event_capabilities: [],
    category_keys: ['user', 'tool_results'],
    tokens: {
      recorded: [],
      recorded_total: 0,
      not_recorded: ['system_prompt', 'tool_schemas'],
      turns_read: 1,
      turns: 1,
      truncated: false,
    },
  };
}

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

const STATS = {
  turns: 1,
  input_tokens: 1_402_000,
  output_tokens: 23_400,
  cache_read_tokens: 1_210_000,
  cache_write_tokens: 0,
  uncached_input_tokens: 192_000,
  cache_hit_ratio: 0.86,
  output_tokens_per_second: 61.2,
};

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

const PLAN = [
  'Read the logger module',
  'Add a JSON formatter',
  'Wire the formatter into setup',
  'Add tests for the formatter',
  'Update the README',
  'Run the test suite',
];

const planWith = (steps: string[], status: string) => ({
  plan: steps.map((step) => ({ step, status })),
});

const plannedRun = (fields: Parameters<typeof attempt>[1] = {}) =>
  attempt(
    [
      happened('turn_started'),
      call('update_plan', planWith(PLAN, 'completed'), 'Plan updated'),
      text('Structured logging is in place. All 48 tests pass.'),
      happened('turn_completed'),
    ],
    fields,
  );

test.afterEach(noUnknownCalls);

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
      expect(narrow.width).toBeLessThan(wide.width - 300);
      expect(narrow.x + narrow.width).toBeLessThanOrEqual(beside.x);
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

test('on a phone the composer stays at the bottom while Context loads', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await routeContext(page);
  let answer = () => {};
  const held = new Promise<void>((resolve) => {
    answer = resolve;
  });
  await page.route('**/api/v1/agent/jobs/source/thread/context', async (route) => {
    await held;
    await route.fallback();
  });
  await page.goto('/source');
  await page.getByRole('button', { name: 'context', exact: true }).click();
  await expect(page.getByText('Loading context…')).toBeVisible();
  const dock = page.locator('[data-composer-dock]');
  const loading = await box(dock);
  expect(loading.y + loading.height).toBeCloseTo(844, 0);
  answer();
  // Two cards of the view say it too, until their own reads are in.
  await expect(page.getByText('Loading context…')).toHaveCount(0);
  const loaded = await box(dock);
  expect(loaded.y).toBeCloseTo(loading.y, 0);
});

test.describe('the to-dos and subagents pane', () => {
  test('beside the conversation it opens when asked, narrows the column, and starts closed on the next load', async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width: 1084, height: 685 });
    await configure(request, { attempts: [plannedRun()] });
    await page.goto('/source');
    const column = page.getByRole('region', { name: 'Task progress', exact: true });
    await expect(column).toContainText('All 48 tests pass.');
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

    await page.getByRole('button', { name: 'Show to-dos' }).click();
    await expect(pane).toBeVisible();
    await page.reload();
    await expect(column).toContainText('All 48 tests pass.');
    await expect(pane).toHaveCount(0);
  });

  test('on a phone it is a sheet for this visit only', async ({ page, request }) => {
    await page.setViewportSize({ width: 404, height: 685 });
    await configure(request, { attempts: [plannedRun()] });
    await page.goto('/source');
    await expect(page.getByText('All 48 tests pass.')).toBeVisible();
    const sheet = page.getByRole('dialog', { name: 'To-dos pane' });
    await expect(sheet).toHaveCount(0);

    // A phone's header leaves the to-dos to the line on the message box.
    const todos = page.getByRole('button', { name: 'To-dos 6 of 6 done' });
    await todos.click();
    await expect(sheet).toBeVisible();
    await settled(sheet);
    const found = await box(sheet);
    expect(found.x).toBeGreaterThanOrEqual(0);
    expect(found.x + found.width).toBeLessThanOrEqual(404.5);
    await page.keyboard.press('Escape');
    await expect(sheet).toHaveCount(0);
    await expect(todos).toBeFocused();

    await todos.click();
    await expect(sheet).toBeVisible();
    await page.reload();
    await expect(page.getByText('All 48 tests pass.')).toBeVisible();
    await expect(sheet).toHaveCount(0);
  });
});

const MEASURED = { attempts: [plannedRun({ duration_ms: 168_000 })] };

test.describe('the status line on the composer', () => {
  test('gives the to-dos, the time and the tool calls once, on top of the box', async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width: 1084, height: 685 });
    await configure(request, MEASURED);
    await page.goto('/source');
    const todos = page.getByRole('button', { name: 'To-dos 6 of 6 done' });
    await expect(todos).toHaveText('To-dos6 of 6');
    await expect(todos).not.toHaveAttribute('data-fresh');
    const totals = page.getByRole('group', { name: 'Task totals' });
    await expect(totals).toHaveText('Elapsed 2m 48s · 1 tool call');

    const line = await box(todos.locator('xpath=..'));
    const card = await box(messageBox(page));
    expect(line.height).toBeCloseTo(28, 0);
    expect(Math.abs(line.y + line.height - card.y)).toBeLessThanOrEqual(1);
    const column = page.getByRole('region', { name: 'Task progress', exact: true });
    await expect(page.getByText(/^Task \d/)).toHaveCount(0);
    await expect(column.getByText('This run', { exact: true })).toHaveCount(0);
    await expect(column.getByText('2m 48s', { exact: true })).toHaveCount(0);

    await todos.click();
    await expect(todos).toHaveAttribute('aria-expanded', 'true');
    const pane = page.locator('#job-activity-window');
    await expect(pane).toBeVisible();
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
    await page.setViewportSize({ width: 404, height: 685 });
    const reply = Array.from({ length: 30 }, (_, index) => `Paragraph ${index + 1}.`).join('\n\n');
    await configure(request, {
      jobs: {
        source: {
          state: 'running',
          conversation_state: 'running',
          current_attempt_id: 1,
          started_at: ago(60),
        },
      },
      attempts: [attempt([happened('turn_started', {}, at(30)), text(reply, at(29))])],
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

    const plan = ['Read the logger', 'Add a formatter', 'Run the tests'];
    const called = call('update_plan', planWith(plan, 'pending'), null);
    await emitRecords(request, [opens(3, called)]);
    const todos = page.getByRole('button', { name: 'To-dos 0 of 3 done' });
    await expect(todos).toBeVisible();
    await expect(todos).toHaveAttribute('data-fresh', 'true');
    await page.evaluate(
      () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))),
    );
    expect(await fromEnd()).toBeLessThanOrEqual(1);
  });

  test('on a phone keeps the to-dos alone', async ({ page, request }) => {
    await page.setViewportSize({ width: 404, height: 685 });
    await configure(request, MEASURED);
    await page.goto('/source');
    const todos = page.getByRole('button', { name: 'To-dos 6 of 6 done' });
    await expect(todos).toBeVisible();
    await expect(page.getByRole('group', { name: 'Task totals' })).toBeHidden();
    const line = await box(todos.locator('xpath=..'));
    expect(line.height).toBeCloseTo(28, 0);
    expect(line.x + line.width).toBeLessThanOrEqual(404);
  });
});
