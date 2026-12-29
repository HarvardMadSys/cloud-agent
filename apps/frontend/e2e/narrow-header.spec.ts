import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { ago, box, configure, event, messageBox, noUnknownCalls, taskHeader } from './fixture';
import { expect, test } from './network-change';

const LONG = 'Move the billing exports onto the new queue and retire the old cron jobs';
const TODOS = [
  { content: 'Read the code', status: 'in_progress', activeForm: 'Reading the code' },
  { content: 'Fix it', status: 'pending', activeForm: 'Fixing it' },
];

/** A run under way with to-dos, three subagents and a changed file: every control shows. */
async function busyRun(request: APIRequestContext, job: 'source' | 'other', title: string) {
  const of = (stored: ReturnType<typeof event>) => ({ ...stored, job_id: job });
  await configure(request, {
    jobs: {
      [job]: {
        title,
        state: 'running',
        conversation_state: 'running',
        current_attempt_id: 1,
        started_at: ago(60),
      },
    },
    threadEvents: {
      [job]: [
        event(1, 'lifecycle', { phase: 'started' }, 60),
        event(2, 'lifecycle', { phase: 'workspace_ready' }, 58),
        event(3, 'tool_use', { id: 'plan', name: 'TodoWrite', input: { todos: TODOS } }, 40),
        ...[1, 2, 3].map((n) =>
          event(
            3 + n,
            'tool_use',
            {
              id: `agent_${n}`,
              name: 'Agent',
              input: { description: `Look ${n}`, subagent_type: 'Explore', prompt: 'Look.' },
            },
            30 - n,
          ),
        ),
      ].map(of),
    },
    changes: { [job]: [{ code: 'M', path: 'src/app.ts' }] },
  });
}

/** Holds the answers to one path until the returned call. */
async function hold(page: Page, path: string) {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(
    (url) => url.pathname === path,
    async (route) => {
      await gate;
      await route.continue();
    },
  );
  return release;
}

const outline = (page: Page) => page.locator('[data-task-opening] header');
const subagents = (page: Page) => taskHeader(page).locator('[data-activity-toggle="subagents"]');
const STOP = { name: /^(Stop|停止)$/ };
const stop = (page: Page) => taskHeader(page).getByRole('button', STOP);
const follow = (page: Page) => messageBox(page).locator('textarea');

/** The header's height and the place of its second row, as laid out: a page can still slide in. */
function rows(header: Locator) {
  return header.evaluate((element: HTMLElement) => ({
    height: element.offsetHeight,
    controls: element.querySelector<HTMLElement>('.agent-conversation-controls')!.offsetTop,
  }));
}

/** Every control of the header's second row that shows: where it is, and whether it is a tab. */
function row(page: Page) {
  return taskHeader(page)
    .locator('.agent-conversation-controls')
    .evaluate((controls) => {
      const { left, right } = controls.getBoundingClientRect();
      const shown = [...controls.querySelectorAll('button')].filter((button) =>
        button.checkVisibility({ visibilityProperty: true }),
      );
      return shown.map((button) => {
        const found = button.getBoundingClientRect();
        return {
          name: button.getAttribute('aria-label') ?? button.textContent,
          tab: button.closest('nav') !== null,
          cut: button.scrollWidth > button.clientWidth,
          middle: found.top + found.height / 2,
          width: button.offsetWidth,
          height: button.offsetHeight,
          inside: found.left >= left - 0.5 && found.right <= right + 0.5,
        };
      });
    });
}

/** Every control whole and touch-sized, and all in one row. */
async function expectOneTouchRow(page: Page, count: number) {
  const controls = await expectTouchSized(page, count);
  for (const { name, middle } of controls) {
    expect(middle, `${name} is in the row`).toBeCloseTo(controls[0].middle, 0);
  }
}

async function expectTouchSized(page: Page, count: number) {
  const controls = await row(page);
  expect(controls.map(({ name }) => name)).toHaveLength(count);
  for (const { name, tab, width, height, inside } of controls) {
    expect(inside, `${name} is in the header`).toBe(true);
    expect(height, name!).toBeGreaterThanOrEqual(44);
    if (!tab) expect(width, name!).toBeGreaterThanOrEqual(44);
  }
  return controls;
}

test.afterEach(noUnknownCalls);

test.describe('on a touch screen', () => {
  test.use({ isMobile: true, hasTouch: true });

  // The three views, subagents, the activity control and the workspace; Stop is in the message box.
  // From 640px the header has it, Changes and its own to-dos too.
  for (const { width, locale, controls } of [
    { width: 320, locale: 'en', controls: 6 },
    { width: 360, locale: 'en', controls: 6 },
    { width: 400, locale: 'en', controls: 6 },
    { width: 480, locale: 'en', controls: 6 },
    { width: 640, locale: 'en', controls: 9 },
    { width: 320, locale: 'zh-CN', controls: 6 },
    { width: 400, locale: 'zh-CN', controls: 6 },
  ]) {
    test(`at ${width}px in ${locale} the header of a task opened by its address keeps its height as its data arrives`, async ({
      page,
      request,
    }) => {
      await page.setViewportSize({ width, height: 800 });
      await page.addInitScript((value) => localStorage.setItem('agents.locale', value), locale);
      await busyRun(request, 'source', LONG);
      const answerTask = await hold(page, '/api/v1/agent/jobs/source/thread');
      const answerEvents = await hold(page, '/api/v1/agent/jobs/source/thread/events');
      await page.goto('/source');
      await expect(outline(page)).toBeVisible();
      const reserved = await rows(outline(page));

      answerTask();
      await expect(
        (width < 640 ? messageBox(page) : taskHeader(page)).getByRole('button', STOP),
      ).toBeVisible();
      await expect(follow(page)).toBeVisible();
      expect(await rows(taskHeader(page))).toEqual(reserved);

      answerEvents();
      await expect(subagents(page)).toHaveText('3');
      expect(await rows(taskHeader(page))).toEqual(reserved);
      await expectOneTouchRow(page, controls);
    });
  }

  for (const width of [320, 400]) {
    test(`at ${width}px a running task opened from a finished one leaves the header's rows as they were`, async ({
      page,
      request,
    }) => {
      await page.setViewportSize({ width, height: 800 });
      await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
      await busyRun(request, 'other', 'Fix it');
      await page.goto('/source');
      await expect(follow(page)).toBeVisible();
      const finished = await rows(taskHeader(page));
      await expectOneTouchRow(page, 5);

      const answerTask = await hold(page, '/api/v1/agent/jobs/other/thread');
      await page.getByRole('button', { name: 'Expand task list', exact: true }).click();
      await page
        .locator('#agents-sidebar')
        .getByRole('link', { name: 'Fix it', exact: true })
        .click();
      await page.waitForURL('**/other');
      await expect(outline(page).getByRole('heading', { name: 'Fix it' })).toBeVisible();
      expect(await rows(outline(page))).toEqual(finished);

      answerTask();
      await expect(subagents(page)).toHaveText('3');
      expect(await rows(taskHeader(page))).toEqual(finished);
      await expectOneTouchRow(page, 6);
    });
  }

  test('at 400px the to-dos open from the message box, and closing them gives focus back to it', async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width: 400, height: 800 });
    await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
    await busyRun(request, 'source', LONG);
    await page.goto('/source');
    await expect(subagents(page)).toHaveText('3');
    await expect(page.getByRole('button', { name: 'Show to-dos' })).toHaveCount(0);
    const todos = page.getByRole('button', { name: 'To-dos 0 of 2 done' });

    await todos.click();
    const sheet = page.getByRole('dialog', { name: 'To-dos pane' });
    await expect(
      sheet.getByText('Reading the code').or(sheet.getByText('Read the code')),
    ).toBeVisible();
    await sheet.getByRole('button', { name: 'Close to-dos' }).click();
    await expect(sheet).toHaveCount(0);
    await expect(todos).toBeFocused();
  });

  // It has no message box, so the header has the to-dos' toggle, and wraps rather than cut a tab.
  for (const width of [320, 360, 390]) {
    test(`at ${width}px a subagent's conversation has the to-dos in the header, and whole view tabs`, async ({
      page,
      request,
    }) => {
      await page.setViewportSize({ width, height: 800 });
      await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
      await busyRun(request, 'source', LONG);
      await page.goto('/source');
      await subagents(page).click();
      const sheet = page.getByRole('dialog');
      await sheet.getByRole('button', { name: /Look 1/ }).click();
      await sheet.getByRole('button', { name: 'Close subagents' }).click();
      await expect(sheet).toHaveCount(0);
      await expect(messageBox(page)).toBeHidden();
      await expect(page.getByRole('button', { name: 'Show to-dos' })).toHaveText('0/2');
      const controls = await expectTouchSized(page, 8);
      expect(controls.filter(({ cut }) => cut)).toEqual([]);
    });
  }
});

// The window is as wide as a tablet's; the sidebar beside the header leaves it 446px.
test('beside the sidebar at 768px the first changed file and the first subagent move no control after them', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 768, height: 800 });
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await busyRun(request, 'source', LONG);
  const answerEvents = await hold(page, '/api/v1/agent/jobs/source/thread/events');
  const answerChanges = await hold(page, '/api/v1/agent/jobs/source/git/metadata');
  await page.goto('/source');
  const activity = page.getByRole('button', { name: /^Activity: / });
  await expect(stop(page)).toBeVisible();
  const header = await rows(taskHeader(page));
  const across = async () =>
    Promise.all([stop(page), activity].map(async (control) => (await box(control)).x));
  const before = await across();

  answerEvents();
  await expect(subagents(page)).toHaveText('3');
  answerChanges();
  const changes = taskHeader(page).getByRole('button', { name: /^Changes/ });
  await expect(changes).toHaveText('Changes1');
  expect((await box(changes)).x).toBeLessThan(before[0]);
  expect(await across()).toEqual(before);
  expect(await rows(taskHeader(page))).toEqual(header);
});
