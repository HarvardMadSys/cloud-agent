import type { APIRequestContext, Page } from '@playwright/test';
import { box, configure, event, noUnknownCalls, openTaskSheet, openView } from './fixture';
import { playbackRate, settled } from './motion';
import { expect, test } from './network-change';

// On a phone the to-dos, the subagents and a step's details rise from the foot of the screen, over
// the page they are about, and leave its bar to be seen.

const SCREEN = { width: 393, height: 720 };
const BAR = 52;
test.use({ viewport: SCREEN, isMobile: true, hasTouch: true });
test.beforeEach(({ page }) =>
  page.addInitScript(() => localStorage.setItem('agents.locale', 'en')),
);
test.afterEach(noUnknownCalls);

const TODOS = ['Read the code', 'Fix it', 'Run the tests'].map((content, at) => ({
  content,
  status: at ? 'pending' : 'in_progress',
  activeForm: content,
}));

const running = (request: APIRequestContext) =>
  configure(request, {
    jobs: { source: { state: 'running', conversation_state: 'running', current_attempt_id: 1 } },
    threadEvents: {
      source: [
        event(1, 'message', { text: 'I will fix it.' }, 30),
        event(2, 'tool_use', { id: 'plan', name: 'TodoWrite', input: { todos: TODOS } }, 20),
        event(3, 'tool_use', { id: 'one', name: 'commandExecution', input: 'npm test' }, 10),
        event(4, 'tool_result', { tool_use_id: 'one', content: '142 passed' }, 9),
        event(5, 'tool_use', { id: 'two', name: 'commandExecution', input: 'npm run lint' }, 8),
      ],
    },
  });

const todos = (page: Page) => page.getByRole('dialog', { name: /to-dos/i });
const step = (page: Page) => page.locator('#job-inspector-pane');

async function openTodos(page: Page) {
  const sheet = await openTaskSheet(page);
  await sheet.getByRole('button', { name: /^To-dos/ }).tap();
  await expect(todos(page)).toBeVisible();
}

test('the to-dos rise from the foot of the screen and go back there', async ({ page, request }) => {
  await running(request);
  await page.goto('/source');
  await openTodos(page);
  await settled(page.locator('body'));
  const sheet = await box(todos(page));
  expect(sheet.x).toBe(0);
  expect(sheet.width).toBe(SCREEN.width);
  expect(sheet.y).toBeGreaterThanOrEqual(BAR);
  expect(sheet.y + sheet.height).toBe(SCREEN.height);

  await playbackRate(page, 0.05);
  await todos(page)
    .getByRole('button', { name: /^Close/ })
    .tap();
  const leaving = page.locator('[data-exit-ghost][data-foot]');
  await expect(leaving).toHaveCount(1);
  await expect
    .poll(() => leaving.evaluate((ghost) => ghost.getBoundingClientRect().top))
    .toBeGreaterThan(sheet.y);
  expect(await leaving.evaluate((ghost) => getComputedStyle(ghost).opacity)).toBe('1');
  await playbackRate(page, 1);
  await expect(leaving).toHaveCount(0);
  // The message box has a button of its own for them.
  await expect(page.locator('[data-activity-toggle="todos"]:visible')).toBeFocused();
});

for (const [how, close] of [
  ['Back', (page: Page) => page.goBack()],
  ['Escape', (page: Page) => page.keyboard.press('Escape')],
  ['a tap beside it', (page: Page) => page.touchscreen.tap(SCREEN.width / 2, BAR / 2)],
] as const) {
  test(`${how} closes the to-dos and nothing else`, async ({ page, request }) => {
    await running(request);
    await page.goto('/source');
    await openTodos(page);
    await settled(page.locator('body'));
    await close(page);
    await expect(todos(page)).toHaveCount(0);
    await expect(page).toHaveURL(/\/source$/);
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Source conversation');
  });
}

test('the details of a step keep one height from step to step', async ({ page, request }) => {
  await running(request);
  await page.goto('/source');
  await openView(page, 'trajectory');
  const steps = page.locator('[data-side-pane="view"]:not([data-exit-ghost])');
  let height = 0;
  for (const command of [/npm test/, /npm run lint/]) {
    await steps.getByRole('button', { name: command }).first().tap();
    await expect(step(page)).toBeVisible();
    await settled(page.locator('body'));
    const sheet = await box(step(page));
    expect(sheet.y).toBeGreaterThanOrEqual(BAR);
    expect(sheet.y + sheet.height).toBe(SCREEN.height);
    height ||= sheet.height;
    expect(sheet.height).toBe(height);
    await step(page)
      .getByRole('button', { name: /^Close/ })
      .tap();
    await expect(step(page)).toBeHidden();
  }
  // The trajectory is still there under it.
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/trajectory/i);
});

test('a sheet fades in place with reduced motion', async ({ page, request }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await running(request);
  await page.goto('/source');
  await openTodos(page);
  const top = (await box(todos(page))).y;
  await settled(page.locator('body'));
  expect((await box(todos(page))).y).toBe(top);
});
