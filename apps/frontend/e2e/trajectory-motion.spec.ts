import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { messageBox, taskHeader } from './fixture';
import { playbackRate, settled } from './motion';
import { expect, test } from './network-change';

// How the Trajectory and the Context view move when the reader changes them.
// The page's animations are held still, so what is read after a press is their
// first frame, and a test puts them where it wants them.

let nextId = 0;
function stored(event_type: string, payload: object) {
  nextId += 1;
  return {
    id: nextId,
    seq: nextId,
    attempt_id: 1,
    job_id: 'source',
    turn_no: 1,
    event_type,
    payload,
    created_at: new Date(Date.UTC(2026, 9, 17, 0, 0, nextId)).toISOString(),
  };
}

function call(
  id: string,
  name: string,
  input: object,
  content = 'ok',
  failed = false,
  message?: string,
) {
  return [
    stored('tool_use', { id, name, input, usage_id: message }),
    stored('tool_result', { tool_use_id: id, content, is_error: failed }),
  ];
}

/** Five calls in a group, then forty of two tools in turn, with every ninth failed. */
function commands() {
  nextId = 0;
  return [
    stored('message', { text: 'Looking around.', usage_id: 'm1' }),
    ...Array.from({ length: 5 }, (_, at) =>
      call(`g${at}`, 'Grep', { pattern: `p${at}` }, 'ok', false, 'm1'),
    ).flat(),
    ...Array.from({ length: 40 }, (_, at) =>
      at % 2
        ? call(`c${at}`, 'Bash', { command: `step ${at}` }, 'ok', at % 9 === 0)
        : call(`c${at}`, 'Read', { file_path: `file-${at}` }, 'ok', at % 9 === 0),
    ).flat(),
  ];
}

const TODOS = ['Read the logs', 'Write the parser', 'Run the tests'];

/** Three to-dos with four commands each. */
function planned() {
  nextId = 0;
  const update = (todo: number, status: string) =>
    call(`u${todo}-${status}`, 'TaskUpdate', { taskId: String(todo), status });
  return [
    ...TODOS.flatMap((subject, at) =>
      call(
        `new-${at}`,
        'TaskCreate',
        { subject },
        `Task #${at + 1} created successfully: ${subject}`,
      ),
    ),
    ...TODOS.flatMap((_, at) => [
      ...update(at + 1, 'in_progress'),
      ...Array.from({ length: 4 }, (__, index) =>
        call(`c${at + 1}-${index}`, 'Bash', { command: `part ${at + 1}.${index}` }),
      ).flat(),
      ...update(at + 1, 'completed'),
    ]),
  ];
}

async function configure(request: APIRequestContext, data: object) {
  expect((await request.post('/__fixture/config', { data })).ok()).toBe(true);
}

async function openTrajectory(page: Page) {
  await page.goto('/source');
  await page
    .getByRole('navigation', { name: 'Run views' })
    .getByRole('button', { name: 'trajectory' })
    .click();
  await expect(page.locator('[data-step-key]').first()).toBeVisible();
  // The composer folds as the tab opens, which is no movement of the list.
  await settled(page.locator('body'));
}

/** Holds every animation of the page where it is, and each that starts at its first frame. */
async function hold(page: Page) {
  await playbackRate(page, 0);
}

/**
 * Clicks at once, where a click of the mouse waits until its target has stopped
 * moving, and lets the page draw the first frame of what that starts.
 */
const press = (locator: Locator) =>
  locator.evaluate(async (node: HTMLElement) => {
    node.click();
    for (let frame = 0; frame < 2; frame += 1) await new Promise(requestAnimationFrame);
  });

/** Puts what is moving `ms` into its animation, or at its end. */
async function moveOn(page: Page, ms: number | 'end') {
  await page.evaluate((to) => {
    for (const animation of document.getAnimations()) {
      if (animation.effect?.getComputedTiming().iterations === Infinity) continue;
      if (to === 'end') animation.finish();
      else animation.currentTime = to;
    }
  }, ms);
}

async function y(locator: Locator) {
  const found = await locator.boundingBox();
  if (!found) throw new Error(`Not laid out: ${locator}`);
  return found.y;
}
const opacity = (locator: Locator) =>
  locator.evaluate((node) => Number(getComputedStyle(node).opacity));

const row = (page: Page, id: string) => page.locator(`[data-step-key="tool:source:1:${id}"]`);
const chip = (page: Page, name: string) => page.locator(`[data-step-filter="${name}"]`);
const overview = (page: Page, open: boolean) =>
  page.getByRole('button', { name: 'Execution overview', expanded: open });
const ghosts = (page: Page) => page.locator('[data-exit-ghost]');
const scrollRange = (page: Page) =>
  page
    .getByRole('region', { name: 'Task progress', exact: true })
    .evaluate((node) => node.scrollHeight - node.clientHeight);

test.use({ viewport: { width: 1200, height: 900 } });

test.describe('the step list', () => {
  test.beforeEach(async ({ page, request }) => {
    await configure(request, { threadEvents: { source: commands() } });
    await openTrajectory(page);
    await hold(page);
  });

  test('gives way to the execution overview and closes after it, from wherever it is', async ({
    page,
  }) => {
    const step = row(page, 'c4');
    const folded = await y(step);
    await press(overview(page, false));
    // Focus and the button's state do not wait for the picture.
    await expect(overview(page, true)).toBeFocused();
    expect(Math.abs((await y(step)) - folded)).toBeLessThan(3);
    await expect(ghosts(page).first()).toBeAttached();
    await expect(page.getByTestId('trajectory-overview-strip')).toHaveCount(0);
    // The header's ground ends above the first row, which it would hide otherwise.
    const ground = await page.locator('[data-header-ground]').boundingBox();
    expect(ground!.y + ground!.height).toBeLessThanOrEqual(
      (await y(page.locator('[data-turn-job]').first())) + 1,
    );

    await moveOn(page, 80);
    const half = await y(step);
    expect(half).toBeGreaterThan(folded + 10);
    // A second press turns the rows round from where they are drawn.
    await press(overview(page, true));
    await expect(overview(page, false)).toBeFocused();
    expect(Math.abs((await y(step)) - half)).toBeLessThan(3);
    await moveOn(page, 'end');
    await expect(ghosts(page)).toHaveCount(0);
    expect(await y(step)).toBeCloseTo(folded, 0);

    await press(overview(page, false));
    await moveOn(page, 'end');
    expect(await y(step)).toBeGreaterThan(folded + 40);
  });

  test('slides the rows a step filter keeps and fades out the others', async ({ page }) => {
    const kept = row(page, 'c9');
    const before = await y(kept);
    const apart = before - (await y(row(page, 'c2')));
    const range = await scrollRange(page);
    await press(chip(page, 'errors'));
    await expect(page.locator('[data-step-key]:not([data-context-row])')).toHaveCount(5);
    expect(Math.abs((await y(kept)) - before)).toBeLessThan(5);
    // The copies of the rows that went are no rows: nothing finds a step by them.
    await expect(ghosts(page).first()).toBeAttached();
    await expect(row(page, 'c2')).toHaveCount(0);
    expect(await ghosts(page).first().getAttribute('inert')).toBe('');
    await moveOn(page, 100);
    const between = await y(kept);
    expect(between).toBeLessThan(before - 5);

    await press(chip(page, 'errors'));
    expect(Math.abs((await y(kept)) - between)).toBeLessThan(5);
    expect(await opacity(row(page, 'c2').locator('..'))).toBeLessThan(0.1);
    await moveOn(page, 'end');
    await expect(ghosts(page)).toHaveCount(0);
    expect((await y(kept)) - (await y(row(page, 'c2')))).toBeCloseTo(apart, 0);
    expect(await opacity(row(page, 'c2').locator('..'))).toBe(1);
    expect(await scrollRange(page)).toBe(range);
  });

  test('opens and folds a group of calls with the rows below it', async ({ page }) => {
    const group = page.locator('[data-call-group]');
    const line = await y(group);
    const below = await y(row(page, 'c0'));
    await press(group);
    await expect(group).toHaveAttribute('aria-expanded', 'true');
    expect(await y(group)).toBeCloseTo(line, 0);
    expect(Math.abs((await y(row(page, 'c0'))) - below)).toBeLessThan(3);
    expect(await opacity(row(page, 'g1').locator('..'))).toBeLessThan(0.1);
    await moveOn(page, 'end');
    const opened = await y(row(page, 'c0'));
    expect(opened).toBeGreaterThan(below + 100);

    await press(group);
    await expect(row(page, 'g1')).toHaveCount(0);
    expect(Math.abs((await y(row(page, 'c0'))) - opened)).toBeLessThan(3);
    await moveOn(page, 'end');
    expect(await y(row(page, 'c0'))).toBeCloseTo(below, 0);
    expect(await y(group)).toBeCloseTo(line, 0);
  });

  test('holds its place by where rows are going, not where they are drawn', async ({ page }) => {
    const step = row(page, 'c12');
    await press(page.locator('[data-call-group]'));
    // On its way down, the row is selected and stays in view where it ends.
    await press(step);
    await moveOn(page, 'end');
    await expect(step).toHaveAttribute('aria-current', 'true');
    await expect(step).toBeInViewport();
    const at = await y(step);
    await press(overview(page, false));
    await moveOn(page, 'end');
    await press(overview(page, true));
    await moveOn(page, 'end');
    expect(await y(step)).toBeCloseTo(at, 0);
  });
});

test('Tab brings a step out from under the header, folded or open', async ({ page, request }) => {
  await configure(request, { threadEvents: { source: commands() } });
  await openTrajectory(page);
  const header = page.locator('[data-trajectory-header]');
  for (const open of [false, true]) {
    if (open) {
      // The movement starts a frame after the press.
      await press(overview(page, false));
      await moveOn(page, 'end');
      await expect(ghosts(page)).toHaveCount(0);
    }
    await row(page, 'c30').focus();
    await row(page, 'c30').evaluate((node) => node.scrollIntoView({ block: 'start' }));
    for (const step of ['c29', 'c28', 'c27', 'c26', 'c25']) {
      await page.keyboard.press('Shift+Tab');
      await expect(row(page, step)).toBeFocused();
      await page.evaluate(() => new Promise(requestAnimationFrame));
      const box = (await header.boundingBox())!;
      expect(await y(row(page, step))).toBeGreaterThanOrEqual(box.y + box.height);
    }
  }
});

test('coming back to the window leaves the list where the reader scrolled it', async ({
  page,
  request,
}) => {
  await configure(request, { threadEvents: { source: commands() } });
  await openTrajectory(page);
  await row(page, 'c3').focus();
  await page.keyboard.press('Shift+Tab');
  const step = row(page, 'c2');
  await expect(step).toBeFocused();
  await step.evaluate((node) => node.scrollIntoView({ block: 'end' }));
  await page.mouse.move(600, 500);
  await page.mouse.wheel(0, 900);
  await expect.poll(() => y(step)).toBeLessThan(0);
  const line = await y(step);
  // A window that is left and returned to sends both, and the element keeps the focus.
  const after = await step.evaluate((node) => {
    node.dispatchEvent(new FocusEvent('focusout', { bubbles: true }));
    node.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
    return new Promise<number>((resolve) =>
      requestAnimationFrame(() => resolve(node.getBoundingClientRect().y)),
    );
  });
  await expect(step).toBeFocused();
  expect(after).toBeCloseTo(line, 0);
});

test('a to-do section opens and folds in place, and the sections below move whole', async ({
  page,
  request,
}) => {
  await configure(request, { threadEvents: { source: planned() } });
  await openTrajectory(page);
  await hold(page);
  const headers = page.locator('[data-section-key]');
  const [first, second] = [headers.nth(0), headers.nth(1)];
  const line = await y(first);
  const next = await y(second);
  await press(first);
  expect(await y(first)).toBeCloseTo(line, 0);
  expect(Math.abs((await y(second)) - next)).toBeLessThan(3);
  await moveOn(page, 100);
  const half = await y(second);
  expect(half).toBeGreaterThan(next + 20);
  // Pressed again on the way, and once more.
  await press(first);
  expect(Math.abs((await y(second)) - half)).toBeLessThan(4);
  await press(first);
  expect(Math.abs((await y(second)) - half)).toBeLessThan(8);
  await moveOn(page, 'end');
  expect(await y(first)).toBeCloseTo(line, 0);
  expect(await y(second)).toBeGreaterThan(next + 100);
  // What moved as one is the section, so its guide line went with it.
  await press(second);
  await moveOn(page, 'end');
  await press(first);
  const moving = await page.evaluate(
    () =>
      document
        .getAnimations()
        .map((animation) => (animation.effect as KeyframeEffect).target as HTMLElement)
        .filter((node) => node.dataset.section !== undefined).length,
  );
  expect(moving).toBeGreaterThan(0);
});

test('with reduced motion rows take their places at once and only what is new fades', async ({
  page,
  request,
}) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await configure(request, { threadEvents: { source: commands() } });
  await openTrajectory(page);
  await hold(page);
  const step = row(page, 'c0');
  const before = await y(step);
  await press(page.locator('[data-call-group]'));
  expect(await y(step)).toBeGreaterThan(before + 100);
  const running = await page.evaluate(() =>
    document.getAnimations().map((animation) => ({
      moves: (animation.effect as KeyframeEffect)
        .getKeyframes()
        .some((frame) => 'transform' in frame),
      duration: animation.effect?.getComputedTiming().duration,
    })),
  );
  expect(running.length).toBeGreaterThan(0);
  expect(running.filter(({ moves }) => moves)).toEqual([]);
  expect(new Set(running.map(({ duration }) => duration))).toEqual(new Set([160]));
  await press(overview(page, false));
  await press(chip(page, 'errors'));
  await expect(ghosts(page)).toHaveCount(0);
});

test('opening the overview in another tab does not move the rows in this one', async ({
  page,
  request,
}) => {
  await configure(request, { threadEvents: { source: commands() } });
  await openTrajectory(page);
  const other = await page.context().newPage();
  await openTrajectory(other);
  await overview(other, false).click();
  await expect(overview(other, true)).toBeVisible();

  const header = page.getByTestId('trajectory-overview-toolbar');
  const before = (await header.boundingBox())?.height;
  // Drawn again, for the filter: it still keeps to its own choice.
  await chip(page, 'errors').click();
  await chip(page, 'errors').click();
  await expect(overview(page, false)).toBeVisible();
  expect((await header.boundingBox())?.height).toBe(before);
  // The next visit finds the other tab's choice.
  await openTrajectory(page);
  await expect(overview(page, true)).toBeVisible();
});

/** A run under way that takes a request to stop. */
async function openRunning(page: Page, request: APIRequestContext) {
  const source = {
    state: 'running',
    conversation_state: 'running',
    current_attempt_id: 1,
    started_at: new Date(Date.now() - 60_000).toISOString(),
  };
  await configure(request, {
    jobs: { source },
    threadEvents: { source: [stored('lifecycle', { phase: 'started' })] },
  });
  await page.route('**/api/v1/agent/jobs/source/cancel', (route) =>
    route.fulfill({ json: { id: 'source', state: 'running', cancel_requested: true } }),
  );
  await page.route('**/api/v1/agent/jobs/source/artifacts/images**', (route) =>
    route.fulfill({ json: { images: [], truncated: false } }),
  );
  await page.goto('/source');
}

const stopButton = (page: Page) =>
  page.locator('button[title*="Esc"]').filter({ hasText: /Stop/ }).first();

/** The run has stopped, and the page hears of it. */
async function endStopped(request: APIRequestContext) {
  await configure(request, {
    jobs: {
      source: {
        state: 'cancelled',
        conversation_state: 'idle',
        finished_at: new Date().toISOString(),
      },
    },
  });
  await expect(async () => {
    const frame = { id: 5, event_type: 'job_finished', state: 'cancelled', published_pr_url: null };
    const response = await request.post('/__fixture/emit', {
      data: { job: 'source', events: [frame] },
    });
    expect((await response.json()).streams).toBeGreaterThan(0);
  }).toPass();
}

test('Stop says Stopping… until it has faded', async ({ page, request }) => {
  await openRunning(page, request);
  const button = stopButton(page);
  await button.click();
  await expect(button).toHaveText('Stopping…');
  const words = page.evaluate(
    () =>
      new Promise<string[]>((resolve) => {
        const said: string[] = [];
        const find = () =>
          [...document.querySelectorAll('header button')].find((node) =>
            node.textContent?.includes('Stop'),
          );
        const look = () => {
          const node = find();
          if (node) said.push(node.textContent ?? '');
          const gone = node && getComputedStyle(node.parentElement!).visibility === 'hidden';
          if (gone || !node) resolve([...new Set(said)]);
          else requestAnimationFrame(look);
        };
        look();
      }),
  );
  await endStopped(request);
  expect(await words).toEqual(['Stopping…']);
  await expect(page.getByRole('button', { name: /^Stop/ })).toHaveCount(0);
});

test('on a phone the header is as tall after a stop as before it', async ({ page, request }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openRunning(page, request);
  const header = taskHeader(page);
  // There it is the message box's round button.
  const button = messageBox(page).getByRole('button', { name: /^Stop/ });
  await expect(button).toBeVisible();
  const height = (await header.boundingBox())?.height;
  await button.click();
  await expect(button).toHaveAccessibleName('Stopping…');
  await endStopped(request);
  await expect(page.getByRole('button', { name: /^Stop/ })).toHaveCount(0);
  await expect.poll(async () => (await header.boundingBox())?.height).toBe(height);
});
