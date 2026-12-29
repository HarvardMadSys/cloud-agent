import type { APIRequestContext, Page } from '@playwright/test';
import {
  ago,
  box,
  configure,
  emit,
  emitEvents,
  event,
  hold,
  messageBox,
  noUnknownCalls,
  openTaskSheet,
  openView,
  pill,
  taskActions,
} from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

// A phone's task page has one bar: the list's button, the task's title over its state, and "...",
// whose sheet has what the header of a wider window shows.

const LONG = 'Move the billing exports onto the new queue and retire the old cron jobs';
const TODOS = [
  { content: 'Read the code', status: 'in_progress', activeForm: 'Reading the code' },
  { content: 'Fix it', status: 'pending', activeForm: 'Fixing it' },
];
const SUBAGENTS = [1, 2, 3].map((n) =>
  event(
    10 + n,
    'tool_use',
    {
      id: `agent_${n}`,
      name: 'Agent',
      input: { description: `Look ${n}`, subagent_type: 'Explore', prompt: 'Look.' },
    },
    30 - n,
  ),
);

function requestOf(id: number, inputTokens: number) {
  const last = { inputTokens, cachedInputTokens: 0, outputTokens: 1 };
  const tokenUsage = { total: { inputTokens }, last, modelContextWindow: 200_000 };
  const method = 'thread/tokenUsage/updated';
  const notification = { method, params: { tokenUsage } };
  return event(id, 'raw', { protocol: 'codex-app-server', notification });
}

async function run(
  request: APIRequestContext,
  events: unknown[] = [],
  job: 'source' | 'other' = 'source',
) {
  await configure(request, {
    jobs: {
      [job]: {
        title: LONG,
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
        event(3, 'tool_use', { id: 'call_1', name: 'commandExecution', input: 'npm test' }, 12),
        ...events,
      ].map((stored) => ({ ...(stored as object), job_id: job })),
    },
    changes: { [job]: [{ code: 'M', path: 'src/app.ts' }] },
  });
}

const bar = (page: Page) => page.locator('header.app-bar');
const title = (page: Page) => page.getByRole('heading', { level: 1 });
/** Where the bar's parts are, which nothing that arrives may change. */
const places = async (page: Page) =>
  Promise.all([bar(page), taskActions(page)].map(box)).then(async (parts) => {
    const { x, y } = await box(title(page));
    return [...parts, { x, y }];
  });
const wide = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test.use({ viewport: { width: 393, height: 720 }, isMobile: true, hasTouch: true });
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
});
test.afterEach(noUnknownCalls);

for (const width of [320, 393]) {
  test(`at ${width}px nothing in the bar moves as a task is read, runs and ends`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width, height: 720 });
    await run(request);
    const task = hold(page, ({ pathname }) => pathname === '/api/v1/agent/jobs/source/thread');
    await page.goto('/source');
    await expect.poll(() => task.held.length).toBeGreaterThan(0);
    const empty = await box(bar(page));
    expect(empty.height).toBe(52);

    task.release();
    await expect(pill(page)).toHaveText(/^Running tool·1m \d+s·repository$/);
    await expect(title(page)).toHaveText(LONG);
    const running = await places(page);
    expect(running[0]).toEqual(empty);
    expect(await wide(page)).toBe(0);
    // Only the last part of the line is cut where they do not all fit.
    const cut = await pill(page).evaluate((line) =>
      [...line.children].map((part) => part.scrollWidth > part.clientWidth + 1),
    );
    expect(cut.slice(0, -1)).not.toContain(true);

    await emitEvents(request, [requestOf(20, 188_800)]);
    await expect(pill(page)).toContainText('94%');
    expect(await places(page)).toEqual(running);
    expect(await wide(page)).toBe(0);

    await page.route('**/api/v1/agent/jobs/source/artifacts/images**', (route) =>
      route.fulfill({ json: { images: [], truncated: false } }),
    );
    await configure(request, {
      jobs: { source: { state: 'succeeded', conversation_state: 'idle', finished_at: ago(0) } },
    });
    const ended = { event_type: 'job_finished', state: 'succeeded', published_pr_url: null };
    await emitEvents(request, [{ id: 21, ...ended }]);
    await expect(pill(page)).toHaveText(/^Done/);
    expect(await places(page)).toEqual(running);
  });
}

test('the bar of the next task stands where the last one’s was', async ({ page, request }) => {
  await run(request, [], 'other');
  await page.goto('/source');
  await expect(messageBox(page)).toBeVisible();
  const before = await places(page);
  const task = hold(page, ({ pathname }) => pathname === '/api/v1/agent/jobs/other/thread');
  await page.getByRole('button', { name: 'Expand task list', exact: true }).tap();
  await page.locator('#agents-sidebar').getByRole('link', { name: LONG }).tap();
  await expect(title(page)).toHaveText(LONG);
  await settled(page.locator('body'));
  expect(await box(bar(page))).toEqual(before[0]);
  task.release();
  await expect(pill(page)).toHaveText(/^Running tool/);
  expect(await places(page)).toEqual(before);
});

test('the sheet has the task’s parts with what each holds, and gives the focus back', async ({
  page,
  request,
}) => {
  await run(request, [
    event(4, 'tool_use', { id: 'plan', name: 'TodoWrite', input: { todos: TODOS } }, 40),
    requestOf(5, 38_800),
    ...SUBAGENTS,
  ]);
  await page.goto('/source');
  const sheet = await openTaskSheet(page);
  await expect(sheet).toHaveAccessibleName(LONG);
  const tiles = ['Changes', 'Files', 'Terminal', 'trajectory', 'context', 'Environment'];
  for (const name of tiles) {
    await expect(sheet.getByRole('button', { name: new RegExp(`^${name}`) })).toBeVisible();
  }
  await expect(sheet.getByRole('button', { name: /^Changes/ })).toContainText('1');
  await expect(sheet.getByRole('button', { name: /^context/ })).toContainText('19%');
  await expect(sheet.getByRole('button', { name: /^To-dos/ })).toContainText('0/2');
  await expect(sheet.getByRole('button', { name: /^Subagents/ })).toContainText('3');
  // The message box has Stop.
  await expect(sheet.getByRole('button', { name: /^Stop/ })).toHaveCount(0);

  await sheet.getByRole('button', { name: /^Subagents/ }).tap();
  await expect(sheet).toHaveCount(0);
  const pane = page.getByRole('dialog', { name: /subagents/i });
  await expect(pane).toBeVisible();
  // One subagent's conversation has no message box, so the sheet has its Stop.
  await pane.getByRole('button', { name: /Look 1/ }).tap();
  await pane.getByRole('button', { name: 'Close subagents' }).tap();
  await expect(pane).toHaveCount(0);
  await expect(taskActions(page)).toBeFocused();
  await expect(messageBox(page)).toBeHidden();
  const again = await openTaskSheet(page);
  await expect(again.getByRole('button', { name: /^Stop/ })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(again).toHaveCount(0);
  await expect(taskActions(page)).toBeFocused();
});

test('a part takes the bar: its name over the task’s, and the way back to the chat', async ({
  page,
}) => {
  await page.goto('/source');
  await expect(messageBox(page)).toBeVisible();
  const before = await box(bar(page));
  await openView(page, 'trajectory');
  await expect(title(page)).toBeFocused();
  await expect(bar(page)).toContainText('Source conversation');
  await expect(page.getByRole('button', { name: 'Expand task list' })).toBeHidden();
  expect(await box(bar(page))).toEqual(before);
  await expect(pill(page)).toHaveCount(0);
  const sheet = await openTaskSheet(page);
  await expect(sheet.getByRole('button', { name: /^trajectory/ })).toHaveAttribute(
    'aria-current',
    'page',
  );
  // The bar has only the run's mark beside a part.
  await expect(pill(page)).toBeVisible();
  await page.keyboard.press('Escape');

  await page.getByRole('button', { name: 'Back to chat' }).tap();
  await expect(title(page)).toHaveText('Source conversation');
  await expect(taskActions(page)).toBeFocused();
  await expect(page.getByRole('button', { name: 'Expand task list' })).toBeVisible();
});

test('a long state on the smallest phone drops what does not fit, not half of it', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 320, height: 568 });
  await run(request, [requestOf(5, 188_800)]);
  await configure(request, {
    jobs: {
      source: {
        title: LONG,
        state: 'running',
        conversation_state: 'running',
        started_at: ago(23 * 3600 + 59 * 60),
        waiting_for_sign_in: true,
      },
    },
  });
  await page.goto('/source');
  await expect(pill(page)).toContainText('Waiting for sign-in·23h 59m');
  const line = await box(pill(page));
  const actions = await box(taskActions(page));
  expect(line.x + line.width).toBeLessThanOrEqual(actions.x);
  expect(line.height).toBe(18);
  const parts = await pill(page).evaluate((element) => {
    const { right, bottom } = element.getBoundingClientRect();
    return [...element.children].map((part) => {
      const box = part.getBoundingClientRect();
      return { shown: box.top < bottom, whole: box.right <= right + 0.5 };
    });
  });
  expect(parts.filter(({ shown, whole }) => shown && !whole)).toEqual([]);
  expect(parts.slice(0, 2)).toEqual([
    { shown: true, whole: true },
    { shown: true, whole: true },
  ]);
});

test('a context near its end shows in the bar', async ({ page, request }) => {
  await run(request, [requestOf(5, 38_800)]);
  await page.goto('/source');
  await expect(pill(page)).toHaveText(/^Running tool/);
  await expect(pill(page)).not.toContainText('%');
  await expect
    .poll(async () => (await emit(request, { job: 'source' })).streams)
    .toBeGreaterThan(0);
  await emit(request, { job: 'source', events: [requestOf(6, 188_800)] });
  await expect(pill(page)).toContainText('94%');
});

for (const locale of ['en', 'zh-CN'] as const) {
  test(`every control of the sheet is whole and a touch wide on a small phone (${locale})`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width: 320, height: 568 });
    await page.addInitScript((value) => localStorage.setItem('agents.locale', value), locale);
    await run(request, [
      event(4, 'tool_use', { id: 'plan', name: 'TodoWrite', input: { todos: TODOS } }, 40),
      ...SUBAGENTS,
    ]);
    await page.goto('/source');
    await bar(page).locator('button[aria-haspopup="dialog"]').tap();
    const sheet = page.getByRole('dialog');
    await expect(sheet.getByRole('switch')).toBeAttached();
    await settled(sheet);
    const found = await sheet.locator('button, label, a').evaluateAll((controls) =>
      controls.map((control) => {
        const { width, height } = control.getBoundingClientRect();
        const cut = [...control.querySelectorAll('span')].some(
          (part) => part.scrollWidth > part.clientWidth + 1 && !part.matches('.sr-only'),
        );
        return { name: control.textContent, width, height, cut };
      }),
    );
    expect(found.length).toBeGreaterThan(15);
    expect(found.filter(({ cut }) => cut)).toEqual([]);
    const small = found.filter(({ width, height }) => Math.min(width, height) < 44);
    // The switch and Close take a wider touch than they show (`tap-target.css`).
    expect(small.filter(({ name }) => name)).toEqual([]);
    expect(await wide(page)).toBe(0);
  });
}

test('Rename, Archive and Permanently delete work from the sheet', async ({ page }) => {
  const thread_id = 'thread-source';
  await page.route('**/api/v1/agent/jobs/source/title', (route) =>
    route.fulfill({ json: { thread_id, ...route.request().postDataJSON() } }),
  );
  await page.route('**/api/v1/agent/jobs/source/archive', (route) =>
    route.fulfill({ json: { thread_id, archived: true, archived_at: ago(0) } }),
  );
  await page.goto('/source');
  await (await openTaskSheet(page)).getByRole('button', { name: 'Rename' }).tap();
  const field = page.getByRole('textbox', { name: 'Task name' });
  await field.fill('Retire the cron jobs');
  await field.press('Enter');
  await expect(field).toHaveCount(0);
  await expect(title(page)).toHaveText('Retire the cron jobs');
  await expect(taskActions(page)).toBeFocused();

  await (await openTaskSheet(page)).getByRole('button', { name: 'Permanently delete…' }).tap();
  const asked = page.getByRole('dialog', { name: 'Permanently delete this task?' });
  await expect(asked).toBeVisible();
  await asked.getByRole('button', { name: 'Cancel', exact: true }).tap();
  await expect(asked).toHaveCount(0);
  await expect(taskActions(page)).toBeFocused();

  await (await openTaskSheet(page)).getByRole('button', { name: 'Archive task' }).tap();
  await expect(page.locator('#new-task-prompt')).toBeVisible();
  await expect(page.getByRole('status').filter({ hasText: /archived/i })).toBeVisible();
});
