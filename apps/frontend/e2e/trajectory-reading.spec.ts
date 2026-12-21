import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Where the Trajectory's step list stands while a run adds steps and while a
// filter narrows it: it follows its end, holds the reader's place, and keeps a
// row where it was. Only a browser scrolls, so all of it is measured here, at
// the size where the list had the least room.

const COMMAND = 'npm run build';

/** One stored event, recorded `secondsAgo` before now. */
function stored(id: number, event_type: string, payload: object, secondsAgo = 0) {
  return {
    id,
    seq: id,
    attempt_id: 1,
    job_id: 'source',
    turn_no: 1,
    event_type,
    payload,
    created_at: new Date(Date.now() - secondsAgo * 1000).toISOString(),
  };
}

/** Call `index` and its result. Ids leave room for later events. */
function call(index: number, { failed = false, secondsAgo = 0 } = {}) {
  const id = 100 + index * 2;
  return [
    stored(id, 'tool_use', { id: `c${index}`, name: 'Bash', input: { command: `part ${index}` } }),
    stored(id + 1, 'tool_result', { tool_use_id: `c${index}`, content: 'ok', is_error: failed }),
  ].map((event) => ({
    ...event,
    created_at: new Date(Date.now() - secondsAgo * 1000).toISOString(),
  }));
}

/** Forty calls, of which the twentieth and the thirtieth fail. */
const CALLS = 40;
function history() {
  return [
    stored(1, 'lifecycle', { phase: 'workspace_ready' }, 300),
    stored(2, 'lifecycle', { phase: 'turn_started' }, 299),
    ...Array.from({ length: CALLS }, (_, index) =>
      call(index, { failed: index === 20 || index === 30, secondsAgo: 280 - index * 5 }),
    ).flat(),
  ];
}

const running = {
  state: 'running',
  conversation_state: 'running',
  current_attempt_id: 1,
  started_at: new Date(Date.now() - 300_000).toISOString(),
};

async function configure(request: APIRequestContext, config: object) {
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
}

async function emit(request: APIRequestContext, events: unknown[]) {
  await expect(async () => {
    const response = await request.post('/__fixture/emit', { data: { job: 'source' } });
    expect((await response.json()).streams).toBeGreaterThan(0);
  }).toPass();
  const response = await request.post('/__fixture/emit', { data: { job: 'source', events } });
  expect(response.ok()).toBe(true);
}

const view = (page: Page) => page.getByRole('region', { name: 'Task progress', exact: true });
const row = (page: Page, index: number) =>
  page.locator(`[data-step-key="tool:source:1:c${index}"]`);
const newSteps = (page: Page) => page.getByRole('button', { name: /new steps?$/ });
const chip = (page: Page, name: RegExp) =>
  page.getByRole('group', { name: 'Show only' }).getByRole('button', { name });

async function box(locator: Locator) {
  const found = await locator.boundingBox();
  if (!found) throw new Error(`Not laid out: ${locator}`);
  return found;
}

/** How far the list is from its end, in px. */
const fromEnd = (page: Page) =>
  view(page).evaluate((node) => node.scrollHeight - node.clientHeight - node.scrollTop);

/** Scroll the list with the wheel, over its rows. */
async function wheel(page: Page, by: number) {
  const { x, y, width, height } = await box(view(page));
  await page.mouse.move(x + width / 2, y + height / 2);
  await page.mouse.wheel(0, by);
}

async function openTrajectory(page: Page, path = '/source') {
  await page.goto(path);
  await page
    .getByRole('navigation', { name: 'Run views' })
    .getByRole('button', { name: 'trajectory' })
    .click();
  await expect(page.locator('[data-step-key]').first()).toBeAttached();
}

test.use({ viewport: { width: 1084, height: 685 } });

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await (await request.get('/__fixture/state')).json()).unknown).toEqual([]);
});

test.describe('while a run is live', () => {
  test.beforeEach(async ({ request }) => {
    await configure(request, { jobs: { source: running }, threadEvents: { source: history() } });
  });

  test('the list opens at its end and follows new steps there', async ({ page, request }) => {
    await openTrajectory(page);
    await expect(row(page, CALLS - 1)).toBeInViewport();
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);

    for (let index = CALLS; index < CALLS + 5; index += 1) await emit(request, call(index));
    await expect(row(page, CALLS + 4)).toBeInViewport();
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await expect(newSteps(page)).toHaveCount(0);
  });

  test('a reader who scrolled up keeps their place, and a button counts the new steps', async ({
    page,
    request,
  }) => {
    await openTrajectory(page);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await wheel(page, -500);
    await expect.poll(() => fromEnd(page)).toBeGreaterThan(400);
    await expect(newSteps(page)).toHaveCount(0);

    const held = row(page, 24);
    const before = await box(held);
    await emit(request, call(CALLS));
    await expect(newSteps(page)).toHaveText(/1 new step$/);
    await emit(request, [...call(CALLS + 1), ...call(CALLS + 2)]);
    await expect(newSteps(page)).toHaveText(/3 new steps$/);
    expect((await box(held)).y).toBeCloseTo(before.y, 0);

    // The button is clear of the composer, goes to the end, and following resumes.
    const composer = await box(page.locator('[data-composer-dock]'));
    const button = await box(newSteps(page));
    expect(button.y + button.height).toBeLessThan(composer.y);
    await newSteps(page).click();
    await expect(newSteps(page)).toHaveCount(0);
    expect(await fromEnd(page)).toBeLessThanOrEqual(2);
    await emit(request, call(CALLS + 3));
    await expect(row(page, CALLS + 3)).toBeInViewport();
  });

  test('scrolling back to the end follows again', async ({ page, request }) => {
    await openTrajectory(page);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await wheel(page, -400);
    await emit(request, call(CALLS));
    await expect(newSteps(page)).toBeVisible();

    await wheel(page, 2000);
    await expect(newSteps(page)).toHaveCount(0);
    await emit(request, call(CALLS + 1));
    await expect(row(page, CALLS + 1)).toBeInViewport();
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
  });

  test('a step opened from a link stays on screen while steps arrive', async ({
    page,
    request,
  }) => {
    await page.goto('/source#run-1/step-tool:1:c10');
    await expect(row(page, 10)).toHaveAttribute('aria-current', 'true');
    await expect(row(page, 10)).toBeInViewport();
    const before = await box(row(page, 10));

    await emit(request, [...call(CALLS), ...call(CALLS + 1)]);
    await expect(newSteps(page)).toHaveText(/2 new steps$/);
    expect((await box(row(page, 10))).y).toBeCloseTo(before.y, 0);
  });

  test('the step in progress is the last row, with its time, and is said once', async ({
    page,
    request,
  }) => {
    await openTrajectory(page);
    const status = page.getByRole('status', { name: 'Agent status' });
    // Between calls the agent thinks: a row of its own ends the list.
    await expect(status).toHaveText('Thinking…');
    await expect(page.locator('[data-live-row="own"]')).toBeInViewport();
    await expect(page.locator('[data-composer-dock]').getByText('Thinking…')).toHaveCount(0);

    await emit(request, [
      stored(900, 'tool_use', { id: 'build', name: 'Bash', input: { command: COMMAND } }, 12),
    ]);
    const running = page.locator('[data-step-key="tool:source:1:build"]');
    await expect(running).toBeInViewport();
    await expect(running).toHaveText(/npm run build.*1\ds$/);
    await expect(status).toHaveText(`Running ${COMMAND}`);
    // Its own row shows it, so the line for screen readers takes no room.
    expect((await box(page.locator('[data-live-row="step"]'))).height).toBeLessThanOrEqual(1);
    await expect(page.getByText(COMMAND)).toHaveCount(2);
  });
});

test.describe('with a filter on', () => {
  test.beforeEach(async ({ request }) => {
    await configure(request, { threadEvents: { source: history() } });
  });

  test('each match keeps a dimmed row on either side, and the counts are of matches', async ({
    page,
  }) => {
    await openTrajectory(page);
    await chip(page, /^Errors 2$/).click();

    await expect(page.locator('[data-step-key]')).toHaveCount(6);
    await expect(page.locator('[data-context-row]')).toHaveCount(4);
    await expect(page.getByText(/^2 of \d+$/)).toBeVisible();
    await expect(row(page, 19)).toHaveAccessibleName(/^Context, not a match: /);
    await expect(row(page, 19)).toHaveCSS('opacity', '0.6');
    await expect(row(page, 20)).toHaveCSS('opacity', '1');

    // The keys go from match to match.
    await page.keyboard.press('j');
    await page.keyboard.press('j');
    await expect(row(page, 30)).toHaveAttribute('aria-current', 'true');
  });

  test('clearing it keeps the selected row where it was', async ({ page }) => {
    await openTrajectory(page);
    await chip(page, /^Errors 2$/).click();
    await row(page, 30).click();
    await expect(row(page, 30)).toHaveAttribute('aria-current', 'true');
    const before = await box(row(page, 30));

    await chip(page, /^Errors 2$/).click();
    await expect(page.locator('[data-context-row]')).toHaveCount(0);
    expect((await box(row(page, 30))).y).toBeCloseTo(before.y, 0);
  });

  test('clearing the search with nothing selected keeps the row at the top', async ({ page }) => {
    await openTrajectory(page);
    const search = page.getByRole('searchbox', { name: 'Search steps' });
    await search.fill('part 2');
    await expect(row(page, 0)).toHaveCount(0);
    await expect(row(page, 2)).toBeVisible();
    await search.fill('part 20');
    await expect(page.locator('[data-step-key]')).toHaveCount(3);
    const before = await box(row(page, 19));

    await search.fill('');
    await expect(row(page, 0)).toBeAttached();
    expect((await box(row(page, 19))).y).toBeCloseTo(before.y, 0);
  });
});

test('the open overview takes at most 160px and leaves the list most of the room', async ({
  page,
  request,
}) => {
  await page.addInitScript(() => localStorage.setItem('agents.trajectory.overview.expanded', '1'));
  await configure(request, { threadEvents: { source: history() } });
  await openTrajectory(page);

  const header = page.getByTestId('trajectory-overview-toolbar');
  const listHeight = async () => {
    const { y, height } = await box(header);
    return (await box(page.locator('[data-composer-dock]'))).y - y - height;
  };
  expect((await box(header)).height).toBeLessThanOrEqual(160 + 48);
  expect(await listHeight()).toBeGreaterThan(200);

  // Folded, the strip and the one row of controls leave more than half the window.
  await page.getByRole('button', { name: 'Execution overview', expanded: true }).click();
  await expect.poll(listHeight).toBeGreaterThan(685 / 2);
});
