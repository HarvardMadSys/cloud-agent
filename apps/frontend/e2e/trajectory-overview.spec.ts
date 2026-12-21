import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// The Trajectory tab's execution overview, as a browser lays it out. It was a
// card of about 400px that stayed above the steps, so at 1046x685, with the
// composer under the list, no step row was in sight. It is now a one-line
// strip until the reader opens it, and the reader's choice is kept. In Time
// mode each model request is a bar on the recorded clock, where it was a
// one-pixel tick beside tool bars that filled the lane. Only a browser
// measures where the rows and the bars land.

const T0 = Date.parse('2026-10-17T00:00:05.000Z');
const TOOLS = ['Bash', 'Read', 'Grep', 'Edit'];

/**
 * A run of `count` model requests, each calling one tool, as the host stores
 * them. With `retry`, the second half is a second attempt five minutes later.
 */
function run({ count = 12, retry = false } = {}) {
  const events: Record<string, unknown>[] = [];
  let at = T0 + 4000;
  let attempt = 1;
  const push = (event_type: string, payload: Record<string, unknown>) => {
    const id = events.length + 1;
    events.push({
      id,
      seq: id,
      attempt_id: attempt,
      job_id: 'source',
      turn_no: 1,
      event_type,
      payload,
      created_at: new Date(at).toISOString(),
    });
  };
  for (let index = 0; index < count; index += 1) {
    if (retry && index === count / 2) {
      attempt = 2;
      at += 5 * 60_000;
    }
    const usage_id = `msg-${attempt}-${index}`;
    const name = TOOLS[index % TOOLS.length];
    at += 5000 + (index % 4) * 1500;
    push('thinking', { text: `Considering part ${index + 1}`, usage_id });
    at += 900;
    push('message', { text: `Next I will run ${name} for part ${index + 1}.`, usage_id });
    at += 300;
    push('tool_use', {
      id: `call-${index}`,
      name,
      input: { command: `part ${index + 1}` },
      usage_id,
    });
    at += 400 + (index % 3) * 900;
    push('tool_result', { tool_use_id: `call-${index}`, content: `output of part ${index + 1}` });
  }
  return { events, end: at };
}

/** The attempts' recorded totals, which the fixture service does not serve. */
async function routeTelemetry(page: Page, attempts: Record<string, unknown>[]) {
  await page.route('**/api/v1/agent/jobs/trajectory-telemetry', (route) =>
    route.fulfill({ json: { jobs: [{ job_id: 'source', attempts }] } }),
  );
}

function attempt(attempt_id: number, duration_ms: number | null, tool_time_ms: number) {
  return {
    attempt_id,
    attempt_no: attempt_id,
    continuity_mode: null,
    context_status: null,
    duration_ms,
    tool_time_ms,
    tool_calls_truncated: false,
    tool_timing_exact: false,
  };
}

async function configure(request: APIRequestContext, config: Record<string, unknown>) {
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
}

async function openTrajectory(page: Page) {
  await page.goto('/source');
  await page
    .getByRole('navigation', { name: 'Run views' })
    .getByRole('button', { name: 'trajectory' })
    .click();
  await expect(page.locator('[data-step-key]').first()).toBeVisible();
}

async function box(locator: Locator) {
  const found = await locator.boundingBox();
  if (!found) throw new Error(`Not laid out: ${locator}`);
  return found;
}

/** Step rows wholly between the pinned overview and the composer. */
async function rowsInSight(page: Page) {
  const toolbar = await box(page.getByTestId('trajectory-overview-toolbar'));
  const composer = await box(
    page.getByLabel('Add a follow-up', { exact: true }).locator('xpath=ancestor::form[1]'),
  );
  return page.locator('[data-step-key]').evaluateAll(
    (rows, [top, bottom]) =>
      rows.filter((row) => {
        const { top: rowTop, bottom: rowBottom, width } = row.getBoundingClientRect();
        return width > 0 && rowTop >= top - 1 && rowBottom <= bottom + 1;
      }).length,
    [toolbar.y + toolbar.height, composer.y],
  );
}

async function totalWidth(marks: Locator) {
  const widths = await marks.evaluateAll((nodes) =>
    nodes.map((node) => node.getBoundingClientRect().width),
  );
  return { total: widths.reduce((sum, width) => sum + width, 0), narrowest: Math.min(...widths) };
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await (await request.get('/__fixture/state')).json()).unknown).toEqual([]);
});

test.describe('in a 1046x685 window', () => {
  test.use({ viewport: { width: 1046, height: 685 } });

  test('the folded strip leaves several step rows in sight, with a side panel open too', async ({
    page,
    request,
  }) => {
    const { events, end } = run();
    await configure(request, { threadEvents: { source: events } });
    await routeTelemetry(page, [attempt(1, end - T0, 15_500)]);
    await openTrajectory(page);

    const strip = page.getByTestId('trajectory-overview-strip');
    expect((await box(strip)).height).toBeLessThanOrEqual(34);
    expect(await rowsInSight(page)).toBeGreaterThanOrEqual(5);

    // The step's details beside the list.
    await page.locator('[data-step-key]').nth(3).click();
    const close = page.getByRole('button', { name: 'Close details' });
    await expect(close).toBeVisible();
    expect(await rowsInSight(page)).toBeGreaterThanOrEqual(5);
    await close.click();

    // The workspace beside the list.
    await page.getByRole('button', { name: 'Open workspace' }).click();
    await expect(page.locator('#job-workspace-pane')).toBeVisible();
    expect(await rowsInSight(page)).toBeGreaterThanOrEqual(5);
  });

  test('opening the strip moves focus to the card, and the choice outlasts a reload', async ({
    page,
    request,
  }) => {
    const { events, end } = run();
    await configure(request, { threadEvents: { source: events } });
    await routeTelemetry(page, [attempt(1, end - T0, 15_500)]);
    await openTrajectory(page);

    const folded = page.getByRole('button', { name: 'Execution overview', expanded: false });
    const open = page.getByRole('button', { name: 'Execution overview', expanded: true });
    await folded.click();
    await expect(open).toBeFocused();
    await expect(page.getByRole('button', { name: 'Time', exact: true })).toBeVisible();

    await openTrajectory(page);
    await expect(open).toBeVisible();
    await open.click();
    await expect(folded).toBeFocused();
    expect(
      await page.evaluate(() => localStorage.getItem('agents.trajectory.overview.expanded')),
    ).toBe('0');
  });

  test('a running attempt’s recorded execution counts up each second', async ({
    page,
    request,
  }) => {
    const { events } = run();
    await configure(request, {
      threadEvents: { source: events },
      jobs: {
        source: {
          state: 'running',
          conversation_state: 'running',
          current_attempt_id: 1,
          telemetry_attempt_id: 1,
          started_at: new Date(T0).toISOString(),
          finished_at: null,
        },
      },
    });
    await routeTelemetry(page, [attempt(1, null, 15_500)]);
    await page.clock.install({ time: T0 + 100_000 });
    await openTrajectory(page);

    await page.clock.pauseAt(T0 + 200_000);
    await page.clock.runFor(1000);
    const execution = page.getByTestId('trajectory-overview-strip').getByRole('definition').first();
    await expect(execution).toHaveText('3m 21s');
    await page.clock.runFor(2000);
    await expect(execution).toHaveText('3m 23s');
    await expect(execution.locator('[data-live-dot]')).toBeVisible();
  });
});

test.describe('in a 1880x1140 window, with the overview open', () => {
  test.use({ viewport: { width: 1880, height: 1140 } });

  test.beforeEach(async ({ page }) => {
    await page.addInitScript(() =>
      localStorage.setItem('agents.trajectory.overview.expanded', '1'),
    );
  });

  test('Time mode draws each model request as a bar on a clock axis', async ({ page, request }) => {
    const { events, end } = run();
    await configure(request, { threadEvents: { source: events } });
    await routeTelemetry(page, [attempt(1, end - T0, 15_500)]);
    await openTrajectory(page);
    await page.getByRole('button', { name: 'Time', exact: true }).click();

    const model = await totalWidth(page.getByRole('button', { name: /\(assistant, step \d+\)$/ }));
    const tools = await totalWidth(page.getByRole('button', { name: /\(tool, step \d+\)$/ }));
    // No request is a tick any more. The narrowest is the first: nothing in
    // its attempt was recorded before it, so it is drawn from its first
    // output, 0.9s of a two-minute run.
    expect(model.narrowest).toBeGreaterThan(10);
    // The fixture's model requests take about four times its tool calls.
    expect(model.total).toBeGreaterThan(3 * tools.total);
    await expect(page.locator('[data-axis-tick]')).toHaveText(['0', '30s', '1m', '1m 30s', '2m']);
  });

  test('Compress gaps leaves out the idle time between attempts and marks where', async ({
    page,
    request,
  }) => {
    const { events } = run({ retry: true });
    await configure(request, { threadEvents: { source: events } });
    await routeTelemetry(page, [attempt(1, 70_000, 7_000), attempt(2, 75_000, 8_000)]);
    await openTrajectory(page);
    await page.getByRole('button', { name: 'Time', exact: true }).click();

    const compress = page.getByRole('button', { name: 'Compress gaps' });
    await expect(compress).toHaveAttribute('aria-pressed', 'false');
    await expect(page.locator('[data-timeline-break]')).toHaveCount(0);
    const track = await box(page.getByRole('group', { name: /Execution overview; scroll/ }));
    const before = await box(page.getByRole('button', { name: /\(assistant, step 2\)$/ }));

    await compress.click();
    await expect(compress).toHaveAttribute('aria-pressed', 'true');
    const breaks = page.locator('[data-timeline-break]');
    expect(await breaks.count()).toBeGreaterThan(0);
    // With five idle minutes gone, the same request takes more of the track.
    const after = await box(page.getByRole('button', { name: /\(assistant, step 2\)$/ }));
    expect(after.width).toBeGreaterThan(before.width * 2);
    expect(after.x + after.width).toBeLessThan(track.x + track.width);
  });
});
