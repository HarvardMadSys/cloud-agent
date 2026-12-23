import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { conversationEn } from '../src/lib/i18n/dictionaries/conversation';
import { conversationZhCN } from '../src/lib/i18n/dictionaries/conversation.zh-CN';
import { subscriptionSignInEn } from '../src/lib/i18n/dictionaries/subscriptionSignIn';
import { subscriptionSignInZhCN } from '../src/lib/i18n/dictionaries/subscriptionSignIn.zh-CN';
import {
  ONE_ROW_FITS_REM,
  ONE_ROW_FROM_REM,
} from '../src/components/features/agents/job-detail/useHeaderRows';
import {
  ago,
  box,
  configure,
  emitEvents,
  event,
  noUnknownCalls,
  pill,
  taskHeader,
} from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

const TODOS = [
  { content: 'Read the code', status: 'in_progress', activeForm: 'Reading the code' },
  { content: 'Fix it', status: 'pending', activeForm: 'Fixing it' },
];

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
  await configure(request, config);
}

async function finish(page: Page, request: APIRequestContext, ended = 'succeeded') {
  await page.route('**/api/v1/agent/jobs/source/artifacts/images**', (route) =>
    route.fulfill({ json: { images: [], truncated: false } }),
  );
  const config = {
    jobs: { source: { state: ended, conversation_state: 'idle', finished_at: ago(0) } },
  };
  await configure(request, config);
  const frame = { id: 5, event_type: 'job_finished', state: ended, published_pr_url: null };
  await emitEvents(request, [frame]);
}

const views = (page: Page) => page.getByRole('navigation', { name: 'Run views' });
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

async function place(locator: Locator) {
  const { x, y, width } = await box(locator);
  return [Math.round(x), Math.round(y), Math.round(width)];
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
});
test.afterEach(noUnknownCalls);

// One header row at 1680px, two at 1084px; an 884px one keeps no place for a to-dos toggle at zero,
// and a phone's has no Changes either.
for (const width of [1680, 1084, 884, 404]) {
  test(`at ${width}px every control keeps its place as the tab and the run change`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width, height: 685 });
    await page.goto('/source');
    await expect(pill(page)).toHaveText(/^Done/);
    const header = taskHeader(page);
    const height = (await box(header)).height;
    const chat = await tabs(page);
    const shownActivity = await place(activity(page));
    const shownWorkspace = await place(workspace(page));
    await expect(stop(page)).toHaveCount(0);
    const wide = width >= 640;
    const keepsTodos = width >= 1084;
    if (wide) await expect(changes(page)).toHaveText('Changes0');
    else await expect(changes(page)).toHaveCount(0);
    if (keepsTodos) await expect(todosToggle(page)).toHaveText('0/0');
    else await expect(todosToggle(page)).toHaveCount(0);
    const zeroChanges = wide ? await place(changesPlace(page)) : null;
    const zeroTodos = keepsTodos ? await place(todosToggle(page)) : null;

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

    await finish(page, request);
    await expect(pill(page)).toHaveText(/^Done/);
    await expect(stop(page)).toHaveCount(0);
    expect(await place(activity(page))).toEqual(shownActivity);
    expect(await place(workspace(page))).toEqual(shownWorkspace);
    if (shownChanges) expect(await place(changes(page))).toEqual(shownChanges);
    expect((await box(header)).height).toBe(height);
  });
}

// Room kept for a longer count once stood as a gap between Activity and Changes.
test('Activity, Changes and the workspace stand one gap apart at any count, and 99 files move nothing', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 1084, height: 685 });
  const controls = [todosToggle(page), activity(page), changes(page), workspace(page)];
  const laidOut = async (count: number) => {
    const files = Array.from({ length: count }, (_, n) => ({ code: 'M', path: `src/${n}.ts` }));
    await run(request, files, true);
    await page.goto('/source');
    await expect(changes(page)).toHaveText(`Changes${count}`);
    await expect(todosToggle(page)).toHaveText('0/2');
    const boxes = await Promise.all(controls.map(box));
    for (const [index, { x }] of boxes.slice(1).entries()) {
      expect(x - boxes[index].x - boxes[index].width, `gap ${index} at ${count}`).toBeCloseTo(4, 0);
    }
    return boxes.map(({ x, width }) => [Math.round(x), Math.round(width)]);
  };
  const none = await laidOut(0);
  expect(await laidOut(8)).toEqual(none);
  expect(await laidOut(99)).toEqual(none);
  // A third digit widens Changes to its left only.
  const hundreds = await laidOut(347);
  expect(hundreds.at(-1)).toEqual(none.at(-1));
  expect(hundreds[2][1]).toBeGreaterThan(none[2][1]);
});

// At 700px its toggle leads the header's row; a phone's header leaves it to the message box.
for (const width of [700, 404]) {
  test(`at ${width}px the first to-do of a run moves no control of the header`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width, height: 685 });
    await run(request, [], false);
    await page.goto('/source');
    await expect(stop(page)).toBeVisible();
    const header = taskHeader(page);
    const height = (await box(header)).height;
    const controls = [activity(page), stop(page), workspace(page)];
    const before = await Promise.all(controls.map(place));
    const todos = page.getByRole('button', { name: 'Show to-dos' });
    await expect(todos).toHaveCount(0);

    await emitEvents(request, [
      event(5, 'tool_use', { id: 'call_1', name: 'TodoWrite', input: { todos: TODOS } }),
    ]);
    await expect(page.getByRole('button', { name: 'To-dos 0 of 2 done' })).toBeVisible();
    if (width === 700) expect((await box(todos)).x).toBeLessThan(before[0][0]);
    else await expect(todos).toHaveCount(0);
    expect(await Promise.all(controls.map(place))).toEqual(before);
    expect((await box(header)).height).toBe(height);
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
    await expect(page.locator('#agents-workspace > [data-exit-ghost]')).toHaveCount(0);
    await settled(page.locator('main'));
    const slot = await activity(page).evaluate(
      (control) =>
        getComputedStyle(control.closest('.agent-conversation-slot')!.lastElementChild!)
          .transitionDuration,
    );
    expect(slot).toBe('0s');

    await page.locator('#agents-sidebar-toggle').click();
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
 * Samples every frame from now on: the task list's width and the heights of the header, the title
 * and the tabs. Resolves once the first frame is sampled, with a call that resolves with the
 * samples once the list's width has reached `target` and one more frame has been drawn, or after
 * 5s.
 */
async function listFrames(page: Page, target: number) {
  await page.evaluate(
    (target) =>
      new Promise<void>((started) => {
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
    expect(frames.rows.at(-1)![0]).toBe(target);
    return frames;
  };
}

function contentWidth(header: Locator) {
  return header.evaluate((element) => {
    const style = getComputedStyle(element);
    return element.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
  });
}

/**
 * The window's `error` events, where the browser reports a ResizeObserver that resized what it
 * observes within its own callback, and the uncaught errors Playwright sees.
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

async function resizeHeader(header: Locator, target: number) {
  const page = header.page();
  const viewport = page.viewportSize()!;
  const width = viewport.width - ((await contentWidth(header)) - target);
  await page.setViewportSize({ width, height: viewport.height });
  await expect.poll(() => contentWidth(header)).toBe(target);
}

function listWidth(page: Page) {
  return page.evaluate(
    () => document.getElementById('agents-sidebar')!.parentElement!.getBoundingClientRect().width,
  );
}

async function listAt(page: Page, width: string) {
  await page.addInitScript((value) => {
    localStorage.setItem('agents.sidebar.width', value);
  }, width);
}

// The header has two rows in a 1084px window, one in a 2000px one beside the list at its widest,
// and one in a 1729px one, where it is 4px wider than 73rem.
for (const { width, list, rows } of [
  { width: 1084, list: null, rows: 'two' },
  { width: 2000, list: '520', rows: 'one' },
  { width: 1729, list: '520', rows: 'one' },
]) {
  test(`in a ${width}px window the header keeps ${rows} ${rows === 'one' ? 'row' : 'rows'} as the task list closes and opens`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 685 });
    if (list) await listAt(page, list);
    await page.goto('/source');
    await expect(pill(page)).toHaveText(/^Done/);
    const header = taskHeader(page);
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
  const header = taskHeader(page);
  await expect(header).toHaveAttribute('data-rows', 'two');
  const two = (await box(header)).height;
  const toggle = page.locator('#agents-sidebar-toggle');
  // The header changes its rows after the frame's own sample is taken, so the next frame's sample
  // is what was drawn.
  const drawn = (rows: number[][]) =>
    rows.slice(0, -1).map(([listWidth], index) => [listWidth, rows[index + 1][1]]);

  const open = await listWidth(page);
  const moved = (rows: number[][]) => rows.some(([listWidth]) => listWidth > 0 && listWidth < open);

  let frames = await listFrames(page, 0);
  await toggle.click();
  let seen = drawn((await frames()).rows);
  expect(moved(seen)).toBe(true);
  for (const [listWidth, height] of seen) if (listWidth > 0) expect(height).toBe(two);
  await expect(header).toHaveAttribute('data-rows', 'one');
  const one = (await box(header)).height;
  expect(one).toBeLessThan(two);

  frames = await listFrames(page, open);
  await toggle.click();
  seen = drawn((await frames()).rows);
  expect(moved(seen)).toBe(true);
  for (const [listWidth, height] of seen) if (listWidth > 0) expect(height).toBe(two);
  await expect(header).toHaveAttribute('data-rows', 'two');
  expect(await reported()).toEqual([]);
});

async function busiest(request: APIRequestContext) {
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
  await configure(request, config);
}

// The narrowest header that keeps one row: the title still has 10rem. A pixel narrower it has two,
// and takes one again only a little wider, so that it does not flip as it is resized.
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
    const header = taskHeader(page);
    await expect(header).toHaveAttribute('data-rows', 'one');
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
  const header = taskHeader(page);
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

test('controls drawn wider than measured give two rows, not a title cut below 10rem', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 2000, height: 685 });
  await listAt(page, '520');
  await busiest(request);
  const reported = await recordErrors(page);
  await page.goto('/source');
  await expect(pill(page)).toBeVisible();
  const header = taskHeader(page);
  const rem = 16;
  await resizeHeader(header, ONE_ROW_FROM_REM * rem);
  await expect(header).toHaveAttribute('data-rows', 'one');
  const title = page.getByRole('heading', { level: 1 });
  const cut = (await box(title)).width;
  expect(cut).toBeGreaterThanOrEqual(10 * rem);
  const meter = await box(header.locator('.agent-conversation-meter'));
  const room = cut + meter.width + 0.5 * rem;

  // A wider font loads, and the controls take all but 5rem of the title's room.
  await page.addStyleTag({
    content: `.agent-conversation-controls { padding-inline-start: ${room - 5 * rem}px; }`,
  });
  await page.evaluate(() => document.fonts.dispatchEvent(new Event('loadingdone')));
  await expect(header).toHaveAttribute('data-rows', 'two');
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
  await expect(stop(page)).toHaveAttribute('aria-disabled', 'true');
  await expect(stop(page)).toHaveAccessibleName('Stopping…');
  await expect(stop(page)).toBeFocused();
  await page.keyboard.press('Enter');
  await page.keyboard.press('Escape');

  expect(cancels).toBe(1);

  await finish(page, request, 'cancelled');
  await expect(stop(page)).toHaveCount(0);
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
    await pick(page, 'trajectory');
    await expect.poll(underlined).toEqual(['trajectory']);
  });
});

/** The most the pill takes of a one-row header, whose least width was measured with it. */
const PILL_MOST_REM = 12;
/**
 * The pill says this state in the sidebar's words, which in English with a time of hours are about
 * 6px wider than that. It comes only as a run ends.
 */
const SIGN_IN_GROWTH = 16;
/** From the time to the pill's end. */
const PILL_END = 10;

const status = (page: Page) => taskHeader(page).locator('.agent-conversation-status');

/** The pill's place, and how far its last words are from its end. */
function pillLayout(page: Page) {
  return status(page).evaluate((element) => {
    const { left, right } = element.getBoundingClientRect();
    const words = [...element.children].at(-1)!.getBoundingClientRect();
    return { left, right, end: right - words.right };
  });
}

for (const [locale, words, signIn] of [
  ['en', conversationEn, subscriptionSignInEn['conversation.state.signIn']],
  ['zh-CN', conversationZhCN, subscriptionSignInZhCN['conversation.state.signIn']],
] as const) {
  const tool = words['runState.runningTool'];
  const thinking = words['runState.thinking'];

  test(`in ${locale} the status pill has no blank at its end, and one place while a run works`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width: 1084, height: 685 });
    await page.addInitScript((value) => localStorage.setItem('agents.locale', value), locale);
    await run(request, [], false);
    await page.goto('/source');
    await expect(status(page)).toHaveText(new RegExp(`^${tool} 1m \\d\\ds$`));
    await settled(status(page));
    const running = await pillLayout(page);
    expect(running.end).toBeCloseTo(PILL_END, 0);

    await emitEvents(request, [event(5, 'tool_result', { tool_use_id: 'call_2', content: 'ok' })]);
    await expect(status(page)).toHaveText(new RegExp(`^${thinking} 1m \\d\\ds$`));
    expect(await pillLayout(page)).toEqual(running);

    // A run that has ended keeps no room for the state's next words.
    await finish(page, request);
    await expect(status(page)).toHaveText(new RegExp(`^${words['runState.done']} `));
    await settled(status(page));
    const done = await pillLayout(page);
    expect(done.end).toBeCloseTo(PILL_END, 0);
    expect(done.right).toBe(running.right);
    expect(done.left).toBeGreaterThan(running.left);
  });

  test(`in ${locale} the status pill fits a one-row header with every state and a long time`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width: 1084, height: 685 });
    await page.addInitScript((value) => localStorage.setItem('agents.locale', value), locale);
    await run(request, [], false);
    await page.goto('/source');
    await expect(status(page)).toHaveText(new RegExp(`^${tool} `));
    const names = Object.entries(words).flatMap(([key, name]) =>
      key.startsWith('runState.') ? [name] : [],
    );
    expect(names).toEqual(expect.arrayContaining([tool, thinking, words['runState.failed']]));
    const widths = await status(page).evaluate(
      (element, names) =>
        names.map((name) => {
          const copy = element.cloneNode(true) as HTMLElement;
          copy.style.position = 'absolute';
          copy.querySelector('.agent-conversation-state')!.textContent = name;
          copy.querySelector('.agent-conversation-clock')!.textContent = '23h 59m';
          element.parentElement!.append(copy);
          const { width } = copy.getBoundingClientRect();
          copy.remove();
          return [name, width] as const;
        }),
      [...names, signIn],
    );
    for (const [name, width] of widths) {
      const most = PILL_MOST_REM * 16 + (name === signIn ? SIGN_IN_GROWTH : 0);
      expect(width, name).toBeLessThanOrEqual(most);
    }
  });
}
