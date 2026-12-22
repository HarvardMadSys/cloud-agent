import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { conversationActivityEn } from '../src/lib/i18n/dictionaries/conversationActivity';
import { conversationActivityZhCN } from '../src/lib/i18n/dictionaries/conversationActivity.zh-CN';
import { subscriptionSignInEn } from '../src/lib/i18n/dictionaries/subscriptionSignIn';
import { subscriptionSignInZhCN } from '../src/lib/i18n/dictionaries/subscriptionSignIn.zh-CN';
import {
  ONE_ROW_FITS_REM,
  ONE_ROW_FROM_REM,
} from '../src/components/features/agents/job-detail/useHeaderRows';
import { expect, test } from './network-change';

// The task header as a browser lays it out while the reader changes tabs, a
// run starts, changes files and ends, and the task list closes beside it.
// Controls that came and went moved the ones beside them under the pointer,
// the current view tab was wider than it was before it was picked, closing the
// list moved the title into the controls' row as the list moved, and a header
// in one row beside the widest list left the title no width at all. Only a
// browser measures where these land.

/** One of the turn's stored events, recorded `secondsAgo` before now. */
function event(id: number, event_type: string, payload: Record<string, unknown>, secondsAgo = 0) {
  return {
    id,
    attempt_id: 1,
    seq: id,
    event_type,
    payload,
    created_at: new Date(Date.now() - secondsAgo * 1000).toISOString(),
    job_id: 'source',
    turn_no: 1,
  };
}

const ago = (seconds: number) => new Date(Date.now() - seconds * 1000).toISOString();

const TODOS = [
  { content: 'Read the code', status: 'in_progress', activeForm: 'Reading the code' },
  { content: 'Fix it', status: 'pending', activeForm: 'Fixing it' },
];

/**
 * The fixture's job runs a command and has changed `changes`; with `todos`, it
 * wrote its to-dos first.
 */
async function run(
  request: APIRequestContext,
  changes: { code: string; path: string }[],
  todos: boolean,
) {
  const config = {
    jobs: {
      source: {
        state: 'running',
        conversation_state: 'running',
        current_attempt_id: 1,
        started_at: ago(60),
      },
    },
    threadEvents: {
      source: [
        event(1, 'lifecycle', { phase: 'started' }, 60),
        event(2, 'lifecycle', { phase: 'workspace_ready' }, 58),
        ...(todos
          ? [event(3, 'tool_use', { id: 'call_1', name: 'TodoWrite', input: { todos: TODOS } }, 30)]
          : []),
        event(4, 'tool_use', { id: 'call_2', name: 'commandExecution', input: 'npm test' }, 12),
      ],
    },
    changes: { source: changes },
  };
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
}

/** The run ends, and its stream says so. */
async function finish(page: Page, request: APIRequestContext, ended = 'succeeded') {
  await page.route('**/api/v1/agent/jobs/source/artifacts/images**', (route) =>
    route.fulfill({ json: { images: [], truncated: false } }),
  );
  const config = {
    jobs: { source: { state: ended, conversation_state: 'idle', finished_at: ago(0) } },
  };
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
  const frame = { id: 5, event_type: 'job_finished', state: ended, published_pr_url: null };
  const response = await request.post('/__fixture/emit', {
    data: { job: 'source', events: [frame] },
  });
  expect(response.ok()).toBe(true);
}

/** Sends `events` down the open task's stream, once the page has opened it. */
async function emit(request: APIRequestContext, events: unknown[]) {
  await expect(async () => {
    const response = await request.post('/__fixture/emit', { data: { job: 'source' } });
    expect((await response.json()).streams).toBeGreaterThan(0);
  }).toPass();
  const response = await request.post('/__fixture/emit', { data: { job: 'source', events } });
  expect(response.ok()).toBe(true);
}

async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

async function box(locator: Locator) {
  const found = await locator.boundingBox();
  if (!found) throw new Error(`Not laid out: ${locator}`);
  return found;
}

const views = (page: Page) => page.getByRole('navigation', { name: 'Run views' });
const pill = (page: Page) => page.getByRole('group', { name: 'Run status', exact: true });
const activity = (page: Page) => page.getByRole('button', { name: /^Activity: / });
const changes = (page: Page) => page.getByRole('button', { name: /^Changes/ });
const stop = (page: Page) => page.getByRole('button', { name: /^Stop/ });
const todosToggle = (page: Page) => page.getByRole('button', { name: 'Show to-dos' });
/** Changes' place, which keeps its width as the count changes. */
const changesPlace = (page: Page) => page.locator('.agent-conversation-changes-slot');
const workspace = (page: Page) => page.locator('button[aria-controls="job-workspace-pane"]');

async function pick(page: Page, view: string) {
  await views(page).getByRole('button', { name: view }).click();
}

/** Each view tab's left edge and width. */
async function tabs(page: Page) {
  return views(page)
    .getByRole('button')
    .evaluateAll((buttons) =>
      buttons.map((button) => {
        const { x, width } = button.getBoundingClientRect();
        return [x, width];
      }),
    );
}

/** Where a control is drawn, to the pixel. */
async function place(locator: Locator) {
  const { x, y, width } = await box(locator);
  return [Math.round(x), Math.round(y), Math.round(width)];
}

test.beforeEach(async ({ request, page }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

// A 1680px window, where the header beside the open task list has one row; a
// 1084px one, where it has two; an 884px one, where the header keeps no place
// for a to-dos toggle at zero and Changes still shows; and a phone's, without
// Changes. A phone's row has no room for the to-dos toggle too, and wraps once
// it comes, as it did before every control had its place. Changes and, in the
// two wider windows, the to-dos toggle show from the start with a count of
// zero, and stay where they are when the count comes.
for (const width of [1680, 1084, 884, 404]) {
  test(`at ${width}px every control keeps its place as the tab and the run change`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width, height: 685 });
    await page.goto('/source');
    await expect(pill(page)).toHaveText(/^Done/);
    const header = page.locator('header.agent-conversation-header');
    const height = (await box(header)).height;
    const chat = await tabs(page);
    const shownActivity = await place(activity(page));
    const shownWorkspace = await place(workspace(page));
    await expect(stop(page)).toHaveCount(0);
    // Before the turn has changed a file or listed a to-do, Changes and the
    // to-dos toggle show a count of zero. A header below 42rem gives a toggle
    // at zero no place, and a phone has no Changes.
    const wide = width >= 640;
    const keepsTodos = width >= 1084;
    if (wide) await expect(changes(page)).toHaveText('Changes0');
    else await expect(changes(page)).toHaveCount(0);
    if (keepsTodos) await expect(todosToggle(page)).toHaveText('0/0');
    else await expect(todosToggle(page)).toHaveCount(0);
    const zeroChanges = wide ? await place(changesPlace(page)) : null;
    const zeroTodos = keepsTodos ? await place(todosToggle(page)) : null;

    // The activity control and the to-dos toggle are Chat's: the other tabs
    // keep their places, and no tab changes width. The Context tab reads the
    // turn's context while it is open, which the fixture does not serve.
    await page.route('**/thread/context**', (route) => route.fulfill({ status: 404, json: {} }));
    for (const view of ['trajectory', 'context']) {
      await pick(page, view);
      await expect(activity(page)).toHaveCount(0);
      await expect(todosToggle(page)).toHaveCount(0);
      expect(await place(workspace(page))).toEqual(shownWorkspace);
      if (zeroChanges) expect(await place(changesPlace(page))).toEqual(zeroChanges);
      expect(await tabs(page)).toEqual(chat);
    }
    await pick(page, 'chat');
    await expect(activity(page)).toBeVisible();
    expect(await place(activity(page))).toEqual(shownActivity);
    if (zeroTodos) expect(await place(todosToggle(page))).toEqual(zeroTodos);

    // A run that wrote its to-dos and changed a file: Stop takes the place
    // that was kept for it, and Changes and the to-dos toggle count in theirs.
    // A header too narrow to keep the toggle's place has it lead the row, so
    // nothing after it moves.
    await run(request, [{ code: 'M', path: 'src/app.ts' }], wide);
    await page.goto('/source');
    await expect(stop(page)).toBeVisible();
    if (wide) {
      await expect(changes(page)).toHaveText('Changes1');
      expect(await place(changesPlace(page))).toEqual(zeroChanges);
      await expect(todosToggle(page)).toHaveText('0/2');
      expect((await box(todosToggle(page))).x).toBeLessThan(shownActivity[0]);
      if (zeroTodos) {
        expect(await place(todosToggle(page))).toEqual(zeroTodos);
        // Stop, which comes and goes, is before the controls that stay.
        expect((await box(stop(page))).x).toBeLessThan(zeroTodos[0]);
      }
    }
    expect(await place(activity(page))).toEqual(shownActivity);
    expect(await place(workspace(page))).toEqual(shownWorkspace);
    const shownStop = await place(stop(page));
    const shownChanges = wide ? await place(changes(page)) : null;
    expect((await box(header)).height).toBe(height);

    await pick(page, 'trajectory');
    await expect(activity(page)).toHaveCount(0);
    expect(await place(stop(page))).toEqual(shownStop);
    if (shownChanges) expect(await place(changes(page))).toEqual(shownChanges);
    await pick(page, 'chat');

    // The run ends where the reader watches it: Stop fades from its place,
    // and nothing beside it moves.
    await finish(page, request);
    await expect(pill(page)).toHaveText(/^Done/);
    await expect(stop(page)).toHaveCount(0);
    expect(await place(activity(page))).toEqual(shownActivity);
    expect(await place(workspace(page))).toEqual(shownWorkspace);
    if (shownChanges) expect(await place(changes(page))).toEqual(shownChanges);
    expect((await box(header)).height).toBe(height);
  });
}

// Below 42rem the header gives a to-dos toggle at zero no place, so the first
// to-do of a run, which comes while the reader watches, brings the toggle to
// the start of the row, before Stop, and nothing after it moves sideways. In a 700px window
// the row has room for it. On a 404px phone it has not: the controls after the
// view tabs wrap onto a second row, once, and keep their order and their
// distance from the row's end.
for (const width of [700, 404]) {
  test(`at ${width}px the first to-do of a run moves no control after its toggle`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width, height: 685 });
    await run(request, [], false);
    await page.goto('/source');
    await expect(stop(page)).toBeVisible();
    const header = page.locator('header.agent-conversation-header');
    const height = (await box(header)).height;
    const controls = [activity(page), stop(page), workspace(page)];
    const before = await Promise.all(controls.map(place));
    const todos = page.getByRole('button', { name: 'Show to-dos' });
    await expect(todos).toHaveCount(0);

    await emit(request, [
      event(5, 'tool_use', { id: 'call_1', name: 'TodoWrite', input: { todos: TODOS } }),
    ]);
    await expect(todos).toBeVisible();
    // The toggle leads the controls.
    expect((await box(todos)).x).toBeLessThan(before[0][0]);
    const after = await Promise.all(controls.map(place));
    const row = (await box(views(page))).height;
    if (width === 700) {
      expect(after).toEqual(before);
      expect((await box(header)).height).toBe(height);
    } else {
      for (const [index, [x, y, w]] of after.entries()) {
        expect([x, w]).toEqual([before[index][0], before[index][2]]);
        expect(y).toBeGreaterThan(before[index][1]);
      }
      expect((await box(header)).height).toBeGreaterThan(height);
      expect((await box(header)).height).toBeLessThanOrEqual(height + row + 4);
    }
  });
}

test.describe('in a 1084x685 window', () => {
  test.use({ viewport: { width: 1084, height: 685 } });

  test('a control fades in and out of its place over 160ms', async ({ page }) => {
    await page.goto('/source');
    await expect(activity(page)).toBeVisible();
    const fade = await activity(page).evaluate((control) => {
      const style = getComputedStyle(
        control.closest('.agent-conversation-slot')!.lastElementChild!,
      );
      return [style.transitionProperty, style.transitionDuration, style.transitionTimingFunction];
    });
    expect(fade).toEqual(['opacity, visibility', '0.16s', 'cubic-bezier(0.22, 1, 0.36, 1)']);
  });

  test('with reduced motion the list closes at once and nothing in the header fades', async ({
    page,
  }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto('/source');
    await expect(activity(page)).toBeVisible();
    const slot = await activity(page).evaluate(
      (control) =>
        getComputedStyle(control.closest('.agent-conversation-slot')!.lastElementChild!)
          .transitionDuration,
    );
    expect(slot).toBe('0s');

    await page.locator('#agents-sidebar-toggle').click();
    // On the next frame the list is gone and nothing on the page moves.
    const moving = await page.evaluate(
      () =>
        new Promise<{ list: boolean; animations: number }>((resolve) =>
          requestAnimationFrame(() =>
            resolve({
              list: Boolean(document.getElementById('agents-sidebar')),
              animations: document.getAnimations().length,
            }),
          ),
        ),
    );
    expect(moving).toEqual({ list: false, animations: 0 });
  });
});

/**
 * Samples every frame from now on: the task list's width, the task header's
 * height, and the title's and the tabs' heights in it. Resolves once the first
 * frame is sampled, with a call that resolves with the samples once the list's
 * width has reached `target` and one more frame has been drawn, or after 5s.
 */
async function listFrames(page: Page, target: number) {
  await page.evaluate(
    (target) =>
      new Promise<void>((started) => {
        // The frame around the list, as wide as it is drawn.
        const list = () => document.getElementById('agents-sidebar')?.parentElement;
        const header = document.querySelector('header.agent-conversation-header')!;
        const title = header.querySelector('h1')!;
        const tabs = header.querySelector('nav')!;
        const start = performance.now();
        const rows: number[][] = [];
        let after = 0;
        (window as unknown as { listFrames: Promise<unknown> }).listFrames = new Promise(
          (resolve) => {
            const sample = () => {
              const listWidth = list()?.getBoundingClientRect().width ?? 0;
              const { y, height } = header.getBoundingClientRect();
              rows.push([
                listWidth,
                height,
                title.getBoundingClientRect().y - y,
                tabs.getBoundingClientRect().y - y,
              ]);
              if (rows.length === 1) started();
              if (listWidth === target) after += 1;
              if (after > 1 || performance.now() - start > 5000) resolve({ rows });
              else requestAnimationFrame(sample);
            };
            requestAnimationFrame(sample);
          },
        );
      }),
    target,
  );
  return async () => {
    const frames = await page.evaluate(
      () => (window as unknown as { listFrames: Promise<{ rows: number[][] }> }).listFrames,
    );
    // It stopped because the list did, not at the cap.
    expect(frames.rows.at(-1)![0]).toBe(target);
    return frames;
  };
}

/** The header's width inside its padding, which decides its rows. */
function contentWidth(header: Locator) {
  return header.evaluate((element) => {
    const style = getComputedStyle(element);
    return element.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
  });
}

/**
 * Keeps what the page reports from its first script on: the window's `error`
 * events, where the browser reports a ResizeObserver that resized what it
 * observes within its own callback, and the uncaught errors Playwright sees.
 * `reported` reads both.
 */
async function recordErrors(page: Page) {
  const uncaught: string[] = [];
  page.on('pageerror', (error) => uncaught.push(error.message));
  await page.addInitScript(() => {
    const seen: string[] = [];
    (window as unknown as { reportedErrors: string[] }).reportedErrors = seen;
    window.addEventListener('error', (event) => seen.push(event.message));
  });
  return async () => [
    ...uncaught,
    ...(await page.evaluate(
      () => (window as unknown as { reportedErrors: string[] }).reportedErrors,
    )),
  ];
}

/** Resizes the window until the header is `target` px wide inside its padding. */
async function resizeHeader(header: Locator, target: number) {
  const page = header.page();
  const viewport = page.viewportSize()!;
  const width = viewport.width - ((await contentWidth(header)) - target);
  await page.setViewportSize({ width, height: viewport.height });
  await expect.poll(() => contentWidth(header)).toBe(target);
}

/** The task list's width as drawn. */
function listWidth(page: Page) {
  return page.evaluate(
    () => document.getElementById('agents-sidebar')!.parentElement!.getBoundingClientRect().width,
  );
}

/** Opens the task list at `width` px, the widest a reader can drag it to being 520. */
async function listAt(page: Page, width: string) {
  await page.addInitScript((value) => {
    localStorage.setItem('agents.sidebar.width', value);
  }, width);
}

// Where the header's rows are the same with the list open and closed, they do
// not change as it moves: two rows in a 1084px window, one in a 2000px window
// beside the list at its widest, and one in a 1745px window beside the widest
// list, where the header is 4px wider than 74rem and the rail the closed list
// leaves moves with the list (the unit tests check how the rail counts in the
// page's growth). What is in the header does not move within it.
for (const { width, list, rows } of [
  { width: 1084, list: null, rows: 'two' },
  { width: 2000, list: '520', rows: 'one' },
  { width: 1745, list: '520', rows: 'one' },
]) {
  test(`in a ${width}px window the header keeps ${rows} ${rows === 'one' ? 'row' : 'rows'} as the task list closes and opens`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 685 });
    if (list) await listAt(page, list);
    await page.goto('/source');
    await expect(pill(page)).toHaveText(/^Done/);
    const header = page.locator('header.agent-conversation-header');
    await expect(header).toHaveAttribute('data-rows', rows);
    const before = await box(header);
    const title = await box(page.getByRole('heading', { level: 1 }));
    const tabsRow = await box(views(page));
    if (rows === 'two') expect(tabsRow.y).toBeGreaterThan(title.y + title.height);
    else expect(tabsRow.y).toBeLessThan(title.y + title.height);
    const titleIn = title.y - before.y;
    const tabsIn = tabsRow.y - before.y;

    const toggle = page.locator('#agents-sidebar-toggle');
    const open = await listWidth(page);
    for (const closing of [true, false]) {
      const frames = await listFrames(page, closing ? 0 : open);
      await toggle.click();
      const { rows: seen } = await frames();
      const widths = seen.map(([listWidth]) => listWidth);
      // The list narrows or widens over several frames rather than at once.
      expect(widths.some((listWidth) => listWidth > 0 && listWidth < open)).toBe(true);
      expect([widths[0], widths.at(-1)]).toEqual(closing ? [open, 0] : [0, open]);
      for (const [, height, titleY, tabsY] of seen) {
        expect(height).toBe(before.height);
        expect(titleY).toBe(titleIn);
        expect(tabsY).toBe(tabsIn);
      }
      await expect(toggle).toHaveAttribute('aria-expanded', String(!closing));
      await expect(header).toHaveAttribute('data-rows', rows);
    }
  });
}

test('beside the widest list a 1680px window has two rows, and one once the list has closed, never while it moves', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1680, height: 685 });
  await listAt(page, '520');
  const reported = await recordErrors(page);
  await page.goto('/source');
  await expect(pill(page)).toHaveText(/^Done/);
  const header = page.locator('header.agent-conversation-header');
  await expect(header).toHaveAttribute('data-rows', 'two');
  const two = (await box(header)).height;
  const toggle = page.locator('#agents-sidebar-toggle');
  // The header each frame was drawn with, beside the list's width in it. The
  // header changes its rows as the frame resizes it, after the frame's own
  // sample is taken, so the next frame's sample is what was drawn.
  const drawn = (rows: number[][]) =>
    rows.slice(0, -1).map(([listWidth], index) => [listWidth, rows[index + 1][1]]);

  const open = await listWidth(page);
  const moved = (rows: number[][]) => rows.some(([listWidth]) => listWidth > 0 && listWidth < open);

  // Closing, the header keeps two rows while the list moves, and takes one
  // once it has gone.
  let frames = await listFrames(page, 0);
  await toggle.click();
  let seen = drawn((await frames()).rows);
  expect(moved(seen)).toBe(true);
  for (const [listWidth, height] of seen) if (listWidth > 0) expect(height).toBe(two);
  await expect(header).toHaveAttribute('data-rows', 'one');
  const one = (await box(header)).height;
  expect(one).toBeLessThan(two);

  // Opening, it takes two rows as the list starts to move, so the row is never
  // squeezed beside a list that is coming in.
  frames = await listFrames(page, open);
  await toggle.click();
  seen = drawn((await frames()).rows);
  expect(moved(seen)).toBe(true);
  for (const [listWidth, height] of seen) if (listWidth > 0) expect(height).toBe(two);
  await expect(header).toHaveAttribute('data-rows', 'two');
  expect(await reported()).toEqual([]);
});

/** A running fork whose header shows every control it can at once. */
async function busiest(request: APIRequestContext) {
  // Twelve subagents, so the subagent toggle has a count of two digits.
  const subagents = Array.from({ length: 12 }, (_, index) =>
    event(
      10 + index,
      'tool_use',
      {
        id: `agent_${index}`,
        name: 'Agent',
        input: { description: `Look ${index}`, subagent_type: 'Explore', prompt: 'Look.' },
      },
      40 - index,
    ),
  );
  const config = {
    jobs: {
      parent: { title: 'Parent conversation' },
      source: {
        title: 'Move the billing exports onto the new queue and retire the old cron jobs',
        state: 'running',
        conversation_state: 'running',
        current_attempt_id: 1,
        // A time of hours, the pill's widest.
        started_at: ago(86_000),
        forked_from_job_id: 'parent',
        fork_anchor_job_id: 'parent',
      },
    },
    threadEvents: {
      source: [
        event(1, 'lifecycle', { phase: 'started' }, 86_000),
        event(2, 'lifecycle', { phase: 'workspace_ready' }, 85_990),
        event(3, 'tool_use', { id: 'call_1', name: 'TodoWrite', input: { todos: TODOS } }, 50),
        ...subagents,
        event(40, 'tool_use', { id: 'call_2', name: 'commandExecution', input: 'npm test' }, 12),
      ],
    },
    changes: { source: [{ code: 'M', path: 'src/app.ts' }] },
  };
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
}

// The narrowest header that keeps one row, beside the list at its widest, with
// every control that can show at once: the title still has 10rem. A pixel
// narrower the header has two rows, and it takes one again only a little wider
// than it needs, so it does not flip back and forth as it is resized.
for (const locale of ['en', 'zh-CN']) {
  test(`in ${locale} the narrowest one-row header holds every control and 10rem of title`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width: 2000, height: 685 });
    await page.addInitScript((value) => localStorage.setItem('agents.locale', value), locale);
    await listAt(page, '520');
    await busiest(request);
    const reported = await recordErrors(page);
    await page.goto('/source');
    const header = page.locator('header.agent-conversation-header');
    await expect(header).toHaveAttribute('data-rows', 'one');
    // The to-dos and subagent toggles, the activity control, Changes, Stop,
    // the workspace toggle and the fork's badge all show.
    await expect(header.locator('button[aria-controls="job-subagent-pane"]')).toHaveText('12');
    await expect(header.locator('[data-activity-toggle="todos"]')).toBeVisible();
    await expect(header.locator('.agent-conversation-slot[data-shown="true"]')).toHaveCount(5);
    await expect(header.locator('button[aria-controls="job-workspace-pane"]')).toBeVisible();
    await expect(header.getByRole('note')).toBeVisible();

    const rem = 16;
    const resizeTo = (target: number) => resizeHeader(header, target);
    await resizeTo(ONE_ROW_FITS_REM * rem);
    await expect(header).toHaveAttribute('data-rows', 'one');
    const title = await box(page.getByRole('heading', { level: 1 }));
    expect(title.width).toBeGreaterThanOrEqual(10 * rem);
    // Nothing in the header runs past its edge.
    expect(await header.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);

    await resizeTo(ONE_ROW_FITS_REM * rem - 1);
    await expect(header).toHaveAttribute('data-rows', 'two');
    await resizeTo(ONE_ROW_FITS_REM * rem);
    await expect(header).toHaveAttribute('data-rows', 'two');
    await resizeTo(ONE_ROW_FROM_REM * rem);
    await expect(header).toHaveAttribute('data-rows', 'one');
    expect(await reported()).toEqual([]);
  });
}

/** The header's rows in each of the next `count` frames. */
function rowsEachFrame(header: Locator, count: number) {
  return header.evaluate(
    (element, count) =>
      new Promise<string[]>((resolve) => {
        const seen: string[] = [];
        const sample = () => {
          seen.push(element.getAttribute('data-rows') ?? '');
          if (seen.length < count) requestAnimationFrame(sample);
          else resolve(seen);
        };
        requestAnimationFrame(sample);
      }),
    count,
  );
}

// The page is drawn in the browser, not on the server (the server sends a
// spinner until the reader's session is known). The header decides its rows
// before its first frame is painted, and so does the header of the outline
// shown while the task loads, which the task's header replaces. So a wide
// window never shows two rows first.
test('a wide window draws the header in one row from its first frame', async ({ page }) => {
  await page.setViewportSize({ width: 2000, height: 685 });
  await page.addInitScript(() => {
    const seen: string[][] = [];
    (window as unknown as { rowsSeen: string[][] }).rowsSeen = seen;
    const sample = () => {
      const header = document.querySelector('header.agent-conversation-header');
      if (header) {
        const loading = header.closest('[data-task-opening]') ? 'outline' : 'task';
        seen.push([loading, header.getAttribute('data-rows') ?? '']);
      }
      if (seen.length < 10) requestAnimationFrame(sample);
    };
    requestAnimationFrame(sample);
  });
  await page.goto('/source');
  const seen = () => page.evaluate(() => (window as unknown as { rowsSeen: string[][] }).rowsSeen);
  await expect.poll(async () => (await seen()).length).toBe(10);
  const frames = await seen();
  expect(frames.map(([, rows]) => rows)).toEqual(Array(10).fill('one'));
  expect(frames.at(-1)![0]).toBe('task');
});

test('a larger root font size gives two rows where one no longer fits, without a resize', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1600, height: 685 });
  const reported = await recordErrors(page);
  await page.goto('/source');
  await expect(pill(page)).toHaveText(/^Done/);
  const header = page.locator('header.agent-conversation-header');
  await expect(header).toHaveAttribute('data-rows', 'one');

  const rootFont = (size: string) =>
    page.evaluate((value) => {
      document.documentElement.style.fontSize = value;
    }, size);
  await rootFont('20px');
  expect(await contentWidth(header)).toBeLessThan(ONE_ROW_FITS_REM * 20);
  await expect(header).toHaveAttribute('data-rows', 'two');
  await rootFont('');
  expect(await contentWidth(header)).toBeGreaterThanOrEqual(ONE_ROW_FROM_REM * 16);
  await expect(header).toHaveAttribute('data-rows', 'one');
  expect(await reported()).toEqual([]);
});

// The widths above were measured in the fonts the tests use. Where a font
// draws the controls wider, one row would cut the title short, as the row by
// the window's width once cut it to nothing; the header takes two rows
// instead, and one again only once the title would have its 10rem.
test('controls drawn wider than measured give two rows, not a title cut below 10rem', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 2000, height: 685 });
  await listAt(page, '520');
  await busiest(request);
  const reported = await recordErrors(page);
  await page.goto('/source');
  // The task's header, not the outline shown while the task loads.
  await expect(pill(page)).toBeVisible();
  const header = page.locator('header.agent-conversation-header');
  const rem = 16;
  await resizeHeader(header, ONE_ROW_FROM_REM * rem);
  await expect(header).toHaveAttribute('data-rows', 'one');
  const title = page.getByRole('heading', { level: 1 });
  const cut = (await box(title)).width;
  expect(cut).toBeGreaterThanOrEqual(10 * rem);
  // The context meter's place, and the 0.5rem gap beside it, go to the title
  // once the controls leave the two too little (`context-meter.spec.ts`).
  const meter = await box(header.locator('.agent-conversation-meter'));
  const room = cut + meter.width + 0.5 * rem;

  // A wider font loads, and the controls take all but 5rem of the title's room.
  await page.addStyleTag({
    content: `.agent-conversation-controls { padding-inline-start: ${room - 5 * rem}px; }`,
  });
  await page.evaluate(() => document.fonts.dispatchEvent(new Event('loadingdone')));
  await expect(header).toHaveAttribute('data-rows', 'two');
  // It stays there rather than trying one row again.
  expect(await rowsEachFrame(header, 10)).toEqual(Array(10).fill('two'));
  await resizeHeader(header, ONE_ROW_FROM_REM * rem + 5 * rem - 1);
  expect(await rowsEachFrame(header, 5)).toEqual(Array(5).fill('two'));

  await resizeHeader(header, ONE_ROW_FROM_REM * rem + 5 * rem + 1);
  await expect(header).toHaveAttribute('data-rows', 'one');
  expect((await box(title)).width).toBeGreaterThanOrEqual(10 * rem);
  expect(await reported()).toEqual([]);
});

test('Stop pressed from the keyboard keeps focus while it stops, and leaves it beside its place', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 1084, height: 685 });
  let cancels = 0;
  await page.route('**/api/v1/agent/jobs/source/cancel', (route) => {
    cancels += 1;
    return route.fulfill({ json: { id: 'source', state: 'running', cancel_requested: true } });
  });
  await run(request, [], false);
  await page.goto('/source');
  await stop(page).focus();
  await page.keyboard.press('Enter');
  // Stopping, Stop is held rather than disabled, so it keeps focus, and
  // another press asks for nothing more.
  await expect(stop(page)).toHaveAttribute('aria-disabled', 'true');
  await expect(stop(page)).toHaveAccessibleName('Stopping…');
  await expect(stop(page)).toBeFocused();
  await page.keyboard.press('Enter');
  await page.keyboard.press('Escape');

  expect(cancels).toBe(1);

  await finish(page, request, 'cancelled');
  await expect(stop(page)).toHaveCount(0);
  // Focus moves to the control after Stop's place, not to the page.
  await expect(todosToggle(page)).toBeFocused();
});

// Below 42rem a to-dos toggle at zero has no place, and cannot take focus.
test('in a narrow header focus leaves Stop for the next control that has a place', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 700, height: 685 });
  await run(request, [], false);
  await page.goto('/source');
  await expect(todosToggle(page)).toHaveCount(0);
  await stop(page).focus();

  await finish(page, request);
  await expect(stop(page)).toHaveCount(0);
  await expect(activity(page)).toBeFocused();
});

test.describe('with forced colours', () => {
  test.use({ forcedColors: 'active', viewport: { width: 1084, height: 685 } });

  test('the current view tab is underlined in the highlight colour, and no other is', async ({
    page,
  }) => {
    await page.goto('/source');
    await expect(pill(page)).toHaveText(/^Done/);
    // The current tab's rule is drawn as a fill, which forced colours drop.
    const underlined = () =>
      views(page).evaluate((nav) => {
        const probe = document.createElement('span');
        probe.style.color = 'Highlight';
        nav.append(probe);
        const highlight = getComputedStyle(probe).color;
        probe.remove();
        return [...nav.querySelectorAll('button')]
          .filter((tab) => getComputedStyle(tab, '::after').backgroundColor === highlight)
          .map((tab) => tab.textContent);
      });
    await expect.poll(underlined).toEqual(['chat']);
    // Once the colours have moved, after the tab's own transition.
    await pick(page, 'trajectory');
    await expect.poll(underlined).toEqual(['trajectory']);
  });
});

/** What the status pill can say, in one language: each run state's name. */
function stateNames(words: Record<string, string>) {
  return Object.entries(words)
    .filter(([key]) => key.startsWith('runState.') && key !== 'runState.region')
    .map(([, name]) => name);
}

/**
 * How much wider than the pill a run waiting for its owner's sign-in may make
 * it. The pill says that state in the sidebar's words (`RUN_STATE_LABELS`),
 * which in English with a time of hours are about 9px wider than 12rem, so
 * the pill grows for it once, as the run ends (`globals.css`).
 */
const SIGN_IN_GROWTH = 16;

// Where the title can wrap, the pill keeps one width so the title does not
// move as the run goes from one state to the next. That width has to hold the
// longest name in each language, with a time of hours, but for a run waiting
// for its owner's sign-in (`SIGN_IN_GROWTH`).
for (const [locale, words, signIn] of [
  ['en', conversationActivityEn, subscriptionSignInEn['conversation.state.signIn']],
  ['zh-CN', conversationActivityZhCN, subscriptionSignInZhCN['conversation.state.signIn']],
] as const) {
  test(`in ${locale} the status pill holds every state's name with a long time`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1084, height: 685 });
    await page.addInitScript((value) => localStorage.setItem('agents.locale', value), locale);
    await page.goto('/source');
    const status = page.locator('.agent-conversation-status');
    await expect(status).toBeVisible();
    const { fixed, widths } = await status.evaluate(
      (element, names) => {
        // A copy of the pill without its fixed width, saying each name and time
        // as the pill draws them: its dot, the name, a dot between and the time.
        const measure = (name: string) => {
          const copy = element.cloneNode(true) as HTMLElement;
          copy.style.minWidth = '0';
          copy.style.position = 'absolute';
          const dot = copy.firstElementChild!;
          copy.replaceChildren(dot);
          for (const [text, className] of [
            [name, ''],
            ['·', 'text-muted'],
            ['23h 59m', 'tabular-nums text-muted'],
          ]) {
            const part = document.createElement('span');
            part.textContent = text;
            part.className = className;
            copy.append(part);
          }
          element.parentElement!.append(copy);
          const width = copy.getBoundingClientRect().width;
          copy.remove();
          return [name, width] as const;
        };
        return {
          fixed: parseFloat(getComputedStyle(element).minWidth),
          widths: names.map(measure),
        };
      },
      [...stateNames(words), signIn],
    );
    expect(widths).toHaveLength(stateNames(words).length + 1);
    for (const [name, width] of widths.slice(0, -1)) {
      expect(width, name).toBeLessThanOrEqual(fixed);
    }
    expect(widths.at(-1)![1], signIn).toBeLessThanOrEqual(fixed + SIGN_IN_GROWTH);
  });
}
