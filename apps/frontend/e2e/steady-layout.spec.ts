import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// A conversation's page while its run streams, as a browser lays it out. Lines
// that appear under the composer, cards above it and floating controls moved
// what the reader was about to click or covered it, and the composer took the
// Trajectory's step list. Only a browser measures where these land.

const T0 = Date.parse('2026-10-17T00:00:05.000Z');

/** One of the conversation's stored events, `seconds` after T0. */
function event(id: number, event_type: string, payload: Record<string, unknown>, seconds: number) {
  return {
    id,
    seq: id,
    attempt_id: 1,
    job_id: 'source',
    turn_no: 1,
    event_type,
    payload,
    created_at: new Date(T0 + seconds * 1000).toISOString(),
  };
}

/** A turn that said what it will do and ran `count` commands, each with its output. */
function steps(count: number) {
  const events = [event(1, 'lifecycle', { phase: 'turn_started' }, 1)];
  for (let index = 0; index < count; index += 1) {
    const id = events.length + 1;
    const usage_id = `msg-${index}`;
    const at = 5 + index * 10;
    events.push(
      event(id, 'message', { text: `I will look at part ${index + 1}.`, usage_id }, at),
      event(
        id + 1,
        'tool_use',
        { id: `call-${index}`, name: 'commandExecution', input: `ls part${index + 1}`, usage_id },
        at + 1,
      ),
      event(id + 2, 'tool_result', { tool_use_id: `call-${index}`, content: 'done' }, at + 2),
    );
  }
  return events;
}

const RUNNING = {
  state: 'running',
  conversation_state: 'running',
  current_attempt_id: 1,
  telemetry_attempt_id: 1,
  finished_at: null,
};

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

function overlaps(
  a: { x: number; y: number; width: number; height: number },
  b: { x: number; y: number; width: number; height: number },
) {
  return (
    Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x) > 0.5 &&
    Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y) > 0.5
  );
}

/** The conversation's queue with `pending` waiting, on a turn that takes Steer. */
async function routeQueue(page: Page, pending: Record<string, unknown>[] = []) {
  const json = {
    thread_id: 'thread-source',
    pending_messages: pending,
    queue_paused_reason: null,
    latest_job_id: 'source',
    latest_turn_no: 1,
    latest_job_state: 'running',
    mid_turn_input_supported: true,
  };
  await page.route('**/api/v1/agent/threads/thread-source/messages', async (route) => {
    if (route.request().method() === 'GET') await route.fulfill({ json });
    else await route.fallback();
  });
}

const followUp = (page: Page) => page.getByLabel('Add a follow-up', { exact: true });
const composer = (page: Page) => followUp(page).locator('xpath=ancestor::form[1]');

async function open(page: Page) {
  await page.goto('/source');
  await expect(followUp(page)).toBeVisible();
}

async function openTrajectory(page: Page) {
  await page
    .getByRole('navigation', { name: 'Run views' })
    .getByRole('button', { name: 'trajectory' })
    .click();
  await expect(page.locator('[data-step-key]').first()).toBeVisible();
}

/** The buttons of the composer's control row that are drawn, as boxes. */
async function controls(page: Page) {
  return page.locator('.ui-composer-controls').evaluate((row) => {
    const outer = row.getBoundingClientRect();
    const boxes = [...row.querySelectorAll('button')]
      .filter((button) => button.getClientRects().length > 0)
      .map((button) => {
        const rect = button.getBoundingClientRect();
        return {
          name: button.getAttribute('aria-label') ?? '',
          top: rect.top,
          bottom: rect.bottom,
        };
      });
    return {
      left: outer.left,
      right: outer.right,
      scrollWidth: row.scrollWidth,
      width: row.clientWidth,
      boxes,
    };
  });
}

/** The controls share one row and stay inside the composer. */
async function expectOneRow(page: Page) {
  const row = await controls(page);
  expect(row.boxes.length).toBeGreaterThanOrEqual(5);
  expect(row.scrollWidth).toBeLessThanOrEqual(row.width + 1);
  const middles = row.boxes.map((button) => (button.top + button.bottom) / 2);
  for (const [index, middle] of middles.entries()) {
    expect(Math.abs(middle - middles[0]), row.boxes[index].name).toBeLessThan(2);
  }
  // Words that repeat a control's name give way in a narrow composer.
  await expect(page.locator('.ui-composer-controls [data-composer-optional]').first()).toBeHidden();
}

/** Step rows wholly between the Trajectory's pinned toolbar and the composer. */
async function rowsInSight(page: Page) {
  const toolbar = await box(page.getByTestId('trajectory-overview-toolbar'));
  const bottom = (await box(composer(page))).y;
  return page.locator('[data-step-key]').evaluateAll(
    (rows, [top, end]) =>
      rows.filter((row) => {
        const rect = row.getBoundingClientRect();
        return rect.width > 0 && rect.top >= top - 1 && rect.bottom <= end + 1;
      }).length,
    [toolbar.y + toolbar.height, bottom],
  );
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await (await request.get('/__fixture/state')).json()).unknown).toEqual([]);
});

test.describe('in a 1046x685 window', () => {
  test.use({ viewport: { width: 1046, height: 685 } });

  test('the composer keeps its place when the task line on it fills', async ({ page, request }) => {
    // Running, with no start on its row and no tool call yet: nothing to say.
    await configure(request, {
      jobs: { source: RUNNING },
      threadEvents: { source: [event(1, 'message', { text: 'Looking around.' }, 1)] },
    });
    await page.clock.install({ time: T0 + 60_000 });
    await open(page);
    const totals = page.getByLabel('Task totals', { exact: true });
    await expect(totals).toHaveCount(0);
    const before = await box(composer(page));

    await expect
      .poll(async () => (await emit(request, { job: 'source' })).streams)
      .toBeGreaterThan(0);
    await emit(request, {
      job: 'source',
      events: [event(2, 'tool_use', { id: 'call-1', name: 'commandExecution', input: 'ls' }, 50)],
    });
    // A running turn's tool calls are counted once a window.
    await page.clock.runFor(16_000);
    await expect(totals).toHaveText('1 tool call');
    const after = await box(composer(page));
    expect(after.y).toBeCloseTo(before.y, 0);
    expect(after.height).toBeCloseTo(before.height, 0);
  });

  test('the task line counts a running turn up each second, with the same value as Elapsed', async ({
    page,
    request,
  }) => {
    await configure(request, {
      jobs: { source: { ...RUNNING, started_at: new Date(T0).toISOString() } },
      threadEvents: { source: steps(2) },
    });
    await page.clock.install({ time: T0 + 100_000 });
    await open(page);
    // The Trajectory loads its steps before the clock stops.
    await openTrajectory(page);
    await page.clock.pauseAt(T0 + 200_000);
    const totals = page.getByLabel('Task totals', { exact: true });
    const recorded = page.getByTestId('trajectory-overview-strip').getByRole('definition').first();
    for (const seconds of [1, 2]) {
      await page.clock.runFor(1000);
      await expect(recorded).toHaveText(`3m 2${seconds}s`);
      await expect(totals).toHaveText(`Elapsed 3m 2${seconds}s · 2 tool calls`);
    }

    await page
      .getByRole('navigation', { name: 'Run views' })
      .getByRole('button', { name: 'chat' })
      .click();
    await page.clock.runFor(2000);
    await expect(totals).toHaveText('Elapsed 3m 24s · 2 tool calls');
  });

  test('Back to bottom covers no row’s Show tool call or View execution', async ({
    page,
    request,
  }) => {
    await configure(request, { jobs: { source: RUNNING }, threadEvents: { source: steps(12) } });
    await open(page);
    const transcript = page.getByRole('region', { name: 'Task progress', exact: true });
    const controls = page.getByRole('button', { name: /^(Show tool call|View execution)$/ });
    await page.mouse.move(600, 300);
    await page.mouse.wheel(0, -40);
    const back = page.getByRole('button', { name: /^Back to bottom/ });
    await expect(back).toBeVisible();
    // With one turn there is no rail, so it sits on the composer, in a band of
    // the page's surface that the rows scroll under as they do the composer.
    const band = await box(back.locator('..'));
    let checked = 0;
    // Every place a row's controls can pass under it, 12px at a time.
    for (let step = 0; step < 30; step += 1) {
      const button = await box(back);
      expect(button.y).toBeGreaterThanOrEqual(band.y);
      for (const control of await controls.all()) {
        const found = await control.boundingBox();
        if (!found) continue;
        // The part of the control above the band, which the reader sees.
        const seen = { ...found, height: Math.min(found.height, band.y - found.y) };
        if (seen.height <= 0) continue;
        expect(overlaps(seen, button)).toBe(false);
        checked += 1;
      }
      await transcript.evaluate((node) => node.scrollBy(0, -12));
    }
    expect(checked).toBeGreaterThan(0);
  });

  test('the composer’s controls keep one row beside the workspace and the inspector', async ({
    page,
    request,
  }) => {
    await configure(request, { jobs: { source: RUNNING }, threadEvents: { source: steps(6) } });
    await routeQueue(page);
    await open(page);
    // A draft while the turn runs: Steer now joins the row too.
    await followUp(page).fill('Check the tests first');
    await expect(page.getByRole('button', { name: 'Steer now' })).toBeVisible();

    await page.getByRole('button', { name: 'Open workspace' }).click();
    await expect(page.locator('#job-workspace-pane')).toBeVisible();
    await expectOneRow(page);
    await page.getByRole('button', { name: 'Close workspace' }).click();
    // With the whole column, every word is back.
    await expect(
      page.locator('.ui-composer-controls [data-composer-optional]').first(),
    ).toBeVisible();

    await openTrajectory(page);
    await page.locator('[data-step-key]').nth(2).click();
    await expect(page.getByRole('button', { name: 'Close details' })).toBeVisible();
    await expectOneRow(page);
  });

  test('opening / right after closing the side panel leaves the column where it was', async ({
    page,
    request,
  }) => {
    await configure(request, { jobs: { source: RUNNING }, threadEvents: { source: steps(12) } });
    await open(page);
    const before = await box(composer(page));
    await page.getByRole('button', { name: 'Open workspace' }).click();
    await expect(page.locator('#job-workspace-pane')).toBeVisible();
    await page.getByRole('button', { name: 'Close workspace' }).click();
    await expect(page.locator('#job-workspace-pane')).toBeHidden();
    await followUp(page).click();
    await page.keyboard.type('/');
    await expect(page.getByRole('listbox', { name: 'Commands' })).toBeVisible();

    // The transcript's visually hidden status text is laid out by the column,
    // outside the transcript's scroller, so the row that holds the column
    // overflowed by the transcript's height. Bringing that text into view, as
    // focus and the caret do, scrolled the row: the column moved up and a
    // blank band stayed under the composer until a reload.
    const row = page.getByRole('region', { name: 'Task progress', exact: true }).locator('../..');
    await page.evaluate(() => {
      const hidden = document.querySelectorAll('[aria-label="Task progress"] .sr-only');
      hidden[hidden.length - 1]?.scrollIntoView({ block: 'nearest' });
    });
    await row.evaluate((node) => {
      node.scrollTop = 150;
    });
    expect(await row.evaluate((node) => node.scrollTop)).toBe(0);
    const after = await box(composer(page));
    expect(after.y + after.height).toBeCloseTo(before.y + before.height, 0);
  });

  test('the composer stays where it rests while the transcript scrolls back', async ({
    page,
    request,
  }) => {
    await configure(request, { jobs: { source: RUNNING }, threadEvents: { source: steps(12) } });
    await open(page);
    const transcript = page.getByRole('region', { name: 'Task progress', exact: true });
    const end = (node: Element) => node.scrollHeight - node.clientHeight - node.scrollTop;
    await expect.poll(() => transcript.evaluate(end)).toBeLessThan(1);
    const resting = await box(composer(page));
    // The composer stuck to the transcript's lower edge 16px below where it
    // rests at the end, so it dropped as a reader began to scroll back, and
    // rose again at the end. Scrolling the box itself into view, as Playwright
    // does when it retries a click on it, moved it the same way.
    for (const by of [-6, -16, -40, -400]) {
      await transcript.evaluate((node, distance) => node.scrollBy(0, distance), by);
      const shown = await box(composer(page));
      expect(shown.y).toBeCloseTo(resting.y, 0);
      expect(shown.height).toBeCloseTo(resting.height, 0);
    }
    await transcript.evaluate((node) => node.scrollTo(0, node.scrollHeight));
    await followUp(page).evaluate((node) => node.scrollIntoView({ block: 'end', inline: 'end' }));
    expect(await transcript.evaluate(end)).toBeGreaterThan(16);
    const shown = await box(composer(page));
    expect(shown.y).toBeCloseTo(resting.y, 0);
  });

  test('on the Trajectory tab the composer is one line until it is used, and the steps get the room', async ({
    page,
    request,
  }) => {
    await configure(request, { threadEvents: { source: steps(12) } });
    await open(page);
    await openTrajectory(page);
    const resting = await box(composer(page));
    expect(resting.height).toBeLessThanOrEqual(44);
    await expect(page.locator('.ui-composer-controls')).toBeHidden();
    const restingRows = await rowsInSight(page);
    expect(restingRows).toBeGreaterThanOrEqual(8);

    // Focus opens it, and keeps the caret in the box. Open, it adds its row
    // of controls; its box is one line either way until something is written.
    await followUp(page).click();
    await expect(page.locator('.ui-composer-controls')).toBeVisible();
    await expect(followUp(page)).toBeFocused();
    expect(await rowsInSight(page)).toBeLessThanOrEqual(restingRows - 1);
    await page.keyboard.type('x');
    await page.keyboard.press('Backspace');

    // A row clicked at the end of the list is the one selected, though the
    // composer folds and the list moves once the press is over.
    const transcript = page.getByRole('region', { name: 'Task progress', exact: true });
    await transcript.evaluate((node) => node.scrollTo({ top: node.scrollHeight }));
    const last = page.locator('[data-step-key]').last();
    const key = await last.getAttribute('data-step-key');
    await last.click();
    await expect(page.locator(`[data-step-key="${key}"]`)).toHaveAttribute('aria-current', 'true');
    await expect(page.locator('.ui-composer-controls')).toBeHidden();

    // Chat keeps the whole composer.
    await page.getByRole('button', { name: 'Close details' }).click();
    await page
      .getByRole('navigation', { name: 'Run views' })
      .getByRole('button', { name: 'chat' })
      .click();
    await expect(page.locator('.ui-composer-controls')).toBeVisible();
  });

  test('the Trajectory keys move past a resting composer, and are text once it is focused', async ({
    page,
    request,
  }) => {
    await configure(request, { threadEvents: { source: steps(12) } });
    await open(page);
    await openTrajectory(page);
    const selected = page.locator('[data-step-key][aria-current="true"]');
    const controlsRow = page.locator('.ui-composer-controls');

    // From no selection, k goes to the last step, the one by the composer.
    await page.keyboard.press('k');
    await expect(selected).toHaveCount(1);
    const last = await page.locator('[data-step-key]').last().getAttribute('data-step-key');
    await expect(selected).toHaveAttribute('data-step-key', last!);
    await expect(followUp(page)).not.toBeFocused();
    await expect(controlsRow).toBeHidden();
    // It lands below the sticky toolbar and above the composer.
    await expect
      .poll(async () => {
        const row = await box(selected);
        const toolbar = await box(page.getByTestId('trajectory-overview-toolbar'));
        const field = await box(composer(page));
        return row.y >= toolbar.y + toolbar.height - 1 && row.y + row.height <= field.y;
      })
      .toBe(true);
    await page.keyboard.press('k');
    const before = await selected.getAttribute('data-step-key');
    expect(before).not.toBe(last);

    // In the composer the same keys are what the reader types.
    await followUp(page).click();
    await expect(controlsRow).toBeVisible();
    await page.keyboard.type('jk');
    await expect(followUp(page)).toHaveValue('jk');
    await expect(selected).toHaveAttribute('data-step-key', before!);
  });

  test('Skills, opened from the composer on the Trajectory, gives focus back to its message box', async ({
    page,
    request,
  }) => {
    await configure(request, { threadEvents: { source: steps(12) } });
    await open(page);
    await openTrajectory(page);
    const controlsRow = page.locator('.ui-composer-controls');
    const skills = page.getByRole('dialog', { name: 'Skills' });
    const closers: [string, () => Promise<void>][] = [
      ['Escape', () => page.keyboard.press('Escape')],
      ['Close', () => skills.getByRole('button', { name: 'Close skill dialog' }).click()],
      ['Cancel', () => skills.getByRole('button', { name: 'Cancel' }).click()],
    ];
    for (const [how, close] of closers) {
      // From the one-line box: focus opens it, and its + menu offers Skills.
      await followUp(page).click();
      await page.getByRole('button', { name: 'Add to message' }).click();
      await page.getByRole('menuitem', { name: /^Skills/ }).click();
      await expect(skills).toBeVisible();
      await close();
      await expect(skills, how).toBeHidden();
      // The menu item that opened it is gone: focus goes to the message box,
      // and the composer is open around it.
      await expect(followUp(page), how).toBeFocused();
      await expect(controlsRow, how).toBeVisible();
      // Leaving it folds it again for the next round.
      await page.getByRole('searchbox', { name: 'Search steps' }).click();
      await expect(controlsRow, how).toBeHidden();
    }

    // Chat's composer gets focus back the same way.
    await page
      .getByRole('navigation', { name: 'Run views' })
      .getByRole('button', { name: 'chat' })
      .click();
    await followUp(page).click();
    await page.getByRole('button', { name: 'Add to message' }).click();
    await page.getByRole('menuitem', { name: /^Skills/ }).click();
    await expect(skills).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(followUp(page)).toBeFocused();
  });

  test('queued messages over the Trajectory stay clear of its search box', async ({
    page,
    request,
  }) => {
    await configure(request, { jobs: { source: RUNNING }, threadEvents: { source: steps(12) } });
    const pending = [1, 2, 3, 4, 5].map((position) => ({
      id: `apmsg_${position}`,
      thread_id: 'thread-source',
      position,
      state: 'queued',
      revision: 1,
      prompt: `Steer ${position}: check the failing test first.`,
    }));
    await routeQueue(page, pending);
    await open(page);
    await openTrajectory(page);
    const queue = page.getByTestId('pending-message-queue');
    const search = page.getByRole('searchbox', { name: 'Search steps' });
    const toggle = queue.getByRole('button', { name: '5 pending' });
    // One line here until opened.
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect((await box(queue)).y).toBeGreaterThan(
      (await box(search)).y + (await box(search)).height,
    );

    // Opened, with the composer in use too, it still ends below the search box.
    await toggle.click();
    await expect(queue.getByRole('listitem')).toHaveCount(5);
    await followUp(page).click();
    await expect(page.locator('.ui-composer-controls')).toBeVisible();
    const field = await box(search);
    expect((await box(queue)).y).toBeGreaterThanOrEqual(field.y + field.height);
  });
});
