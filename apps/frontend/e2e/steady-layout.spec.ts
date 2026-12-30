import { type Page } from '@playwright/test';
import {
  box,
  configure,
  emitRecords,
  messageBox,
  noUnknownCalls,
  outlineGone,
  overlaps,
} from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';
import { answer, attempt, call, happened, opens, text } from './turns';

const T0 = Date.parse('2026-10-17T00:00:05.000Z');

const seconds = (after: number, took?: number) => ({
  started_at: new Date(T0 + after * 1000).toISOString(),
  duration_ms: took === undefined ? null : took * 1000,
});

const steps = (count: number) => ({
  attempts: [
    attempt([
      happened('turn_started', {}, seconds(1)),
      ...Array.from({ length: count }, (_, index) => {
        const from = 5 + index * 10;
        return [
          answer({}, seconds(from, 2)),
          text(`I will look at part ${index + 1}.`, seconds(from)),
          call('commandExecution', `ls part${index + 1}`, 'done', seconds(from + 1, 1)),
        ];
      }).flat(),
    ]),
  ],
});

const RUNNING = {
  state: 'running',
  conversation_state: 'running',
  current_attempt_id: 1,
  telemetry_attempt_id: 1,
  finished_at: null,
};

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
  // Playwright scrolls the page to click something that still moves, and the composer slides to
  // its one line here: the list would leave its top.
  await settled(page.locator('body'));
}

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

async function expectOneRow(page: Page) {
  const row = await controls(page);
  expect(row.boxes.length).toBeGreaterThanOrEqual(5);
  expect(row.scrollWidth).toBeLessThanOrEqual(row.width + 1);
  const middles = row.boxes.map((button) => (button.top + button.bottom) / 2);
  for (const [index, middle] of middles.entries()) {
    expect(Math.abs(middle - middles[0]), row.boxes[index].name).toBeLessThan(2);
  }
  await expect(page.locator('.ui-composer-controls [data-composer-optional]').first()).toBeHidden();
}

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

test.afterEach(noUnknownCalls);

test.describe('in a 1046x685 window', () => {
  test.use({ viewport: { width: 1046, height: 685 } });

  test('the composer keeps its place when the task line on it fills', async ({ page, request }) => {
    await configure(request, {
      jobs: { source: RUNNING },
      attempts: [attempt([text('Looking around.', seconds(1))])],
    });
    await page.clock.install({ time: T0 + 60_000 });
    await open(page);
    const totals = page.getByLabel('Task totals', { exact: true });
    await expect(totals).toHaveCount(0);
    const before = await box(composer(page));

    await emitRecords(request, [opens(2, call('commandExecution', 'ls', null, seconds(50)))]);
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
      ...steps(2),
    });
    await page.clock.install({ time: T0 + 100_000 });
    await open(page);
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

  test('Back to bottom covers no step’s row or View execution where Chat has room beside them', async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width: 1280, height: 720 });
    await configure(request, { jobs: { source: RUNNING }, ...steps(12) });
    await open(page);
    const transcript = page.getByRole('region', { name: 'Task progress', exact: true });
    const controls = page.getByRole('button', { name: /^(Run ls part\d+|View execution$)/ });
    await outlineGone(page);
    await page.mouse.move(600, 300);
    await page.mouse.wheel(0, -40);
    const back = page.getByRole('button', { name: /^Back to bottom/ });
    await expect(back).toBeVisible();
    // With one turn there is no rail: the button is in the column's margin, beside the rows.
    await expect(page.getByRole('button', { name: /^Run ls part\d+/ })).toHaveCount(12);
    let checked = 0;
    // Every place a row's controls can pass beside it, 12px at a time.
    for (let step = 0; step < 30; step += 1) {
      const button = await box(back);
      for (const control of await controls.all()) {
        const found = await control.boundingBox();
        if (!found) continue;
        expect(overlaps(found, button)).toBe(false);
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
    await configure(request, { jobs: { source: RUNNING }, ...steps(6) });
    await routeQueue(page);
    await open(page);
    await followUp(page).fill('Check the tests first');
    await expect(page.getByRole('button', { name: 'Steer now' })).toBeVisible();

    await page.getByRole('button', { name: 'Open workspace' }).click();
    await expect(page.locator('#job-workspace-pane')).toBeVisible();
    await expectOneRow(page);
    await page.getByRole('button', { name: 'Close workspace' }).click();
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
    await configure(request, { jobs: { source: RUNNING }, ...steps(12) });
    await open(page);
    const before = await box(composer(page));
    await page.getByRole('button', { name: 'Open workspace' }).click();
    await expect(page.locator('#job-workspace-pane')).toBeVisible();
    await page.getByRole('button', { name: 'Close workspace' }).click();
    await expect(page.locator('#job-workspace-pane')).toBeHidden();
    await followUp(page).click();
    await page.keyboard.type('/');
    await expect(page.getByRole('listbox', { name: 'Commands' })).toBeVisible();

    // The transcript's visually hidden status text once overflowed the row that holds the column,
    // so bringing it into view scrolled the row and left a blank band under the composer.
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
    await configure(request, { jobs: { source: RUNNING }, ...steps(12) });
    await open(page);
    const transcript = page.getByRole('region', { name: 'Task progress', exact: true });
    const end = (node: Element) => node.scrollHeight - node.clientHeight - node.scrollTop;
    await expect.poll(() => transcript.evaluate(end)).toBeLessThan(1);
    const resting = await box(composer(page));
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
    await configure(request, steps(12));
    await open(page);
    await openTrajectory(page);
    const resting = await box(composer(page));
    expect(resting.height).toBeLessThanOrEqual(44);
    await expect(page.locator('.ui-composer-controls')).toBeHidden();
    const restingRows = await rowsInSight(page);
    expect(restingRows).toBeGreaterThanOrEqual(8);

    await followUp(page).click();
    await expect(page.locator('.ui-composer-controls')).toBeVisible();
    await expect(followUp(page)).toBeFocused();
    // The controls can show a frame before the composer's new height is laid out.
    await expect.poll(() => rowsInSight(page)).toBeLessThanOrEqual(restingRows - 1);
    await page.keyboard.type('x');
    await page.keyboard.press('Backspace');

    const transcript = page.getByRole('region', { name: 'Task progress', exact: true });
    await transcript.evaluate((node) => node.scrollTo({ top: node.scrollHeight }));
    const last = page.locator('[data-step-key]').last();
    const key = await last.getAttribute('data-step-key');
    await last.click();
    await expect(page.locator(`[data-step-key="${key}"]`)).toHaveAttribute('aria-current', 'true');
    await expect(page.locator('.ui-composer-controls')).toBeHidden();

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
    await configure(request, steps(12));
    await open(page);
    await openTrajectory(page);
    const selected = page.locator('[data-step-key][aria-current="true"]');
    const controlsRow = page.locator('.ui-composer-controls');

    await page.keyboard.press('k');
    await expect(selected).toHaveCount(1);
    const last = await page.locator('[data-step-key]').last().getAttribute('data-step-key');
    await expect(selected).toHaveAttribute('data-step-key', last!);
    await expect(followUp(page)).not.toBeFocused();
    await expect(controlsRow).toBeHidden();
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
    await configure(request, steps(12));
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
      await followUp(page).click();
      await page.getByRole('button', { name: 'Add to message' }).click();
      await page.getByRole('menuitem', { name: /^Skills/ }).click();
      await expect(skills).toBeVisible();
      await close();
      await expect(skills, how).toBeHidden();
      await expect(followUp(page), how).toBeFocused();
      await expect(controlsRow, how).toBeVisible();
      await page.getByRole('searchbox', { name: 'Search steps' }).click();
      await expect(controlsRow, how).toBeHidden();
    }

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
    await configure(request, { jobs: { source: RUNNING }, ...steps(12) });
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
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect((await box(queue)).y).toBeGreaterThan(
      (await box(search)).y + (await box(search)).height,
    );

    await toggle.click();
    await expect(queue.getByRole('listitem')).toHaveCount(5);
    await followUp(page).click();
    await expect(page.locator('.ui-composer-controls')).toBeVisible();
    const field = await box(search);
    expect((await box(queue)).y).toBeGreaterThanOrEqual(field.y + field.height);
  });
});

for (const { width, height } of [
  { width: 1440, height: 900 },
  { width: 390, height: 664 },
]) {
  test(`what stands over a conversation leaves the message box in a ${width}x${height} window`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width, height });
    await configure(request, steps(30));
    await page.route('**/api/v1/agent/jobs/source/thread?*', async (route) => {
      const thread = await (await route.fetch()).json();
      await route.fulfill({ json: { ...thread, next_cursor: 'older' } });
    });
    await open(page);
    await expect(page.getByRole('button', { name: 'Load older history' })).toBeVisible();
    await outlineGone(page);
    const main = page.locator('#agents-workspace');
    expect(await main.evaluate((node) => node.scrollHeight - node.clientHeight)).toBe(0);
    const { y, height: tall } = await box(messageBox(page));
    expect(y + tall).toBeLessThanOrEqual(height);
  });
}
