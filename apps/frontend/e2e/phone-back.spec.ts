import type { Page } from '@playwright/test';
import { ATTEMPT } from './contextFixture';
import {
  configure,
  holdDown,
  listButton,
  messageBox,
  noUnknownCalls,
  openView,
  openWorkspace,
  taskActions,
} from './fixture';
import { STEPS } from './lookSteps';
import { settled } from './motion';
import { expect, test } from './network-change';
import { routeOwnerUsage } from './usageFixtures';

// Back on a phone: it closes what is open over the page, one thing for one press, and then leaves
// the page as it does anywhere.

test.use({ viewport: { width: 393, height: 720 }, isMobile: true, hasTouch: true });
test.beforeEach(async ({ page, request }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await configure(request, { attempts: [ATTEMPT] });
});
test.afterEach(noUnknownCalls);

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true });
const openList = (page: Page) => listButton(page).tap();
const list = (page: Page) => page.locator('#agents-sidebar');
const path = (page: Page) => new URL(page.url()).pathname;

/** The task page, come to from New task, so that there is a page to go back to. */
async function openTask(page: Page) {
  await page.goto('/');
  await openList(page);
  await list(page)
    .getByRole('link', { name: /^Source conversation/ })
    .tap();
  await expect(messageBox(page)).toBeVisible();
  await expect.poll(() => path(page)).toBe('/source');
}

test('closes the workspace, a dialog over it first, and then goes back to New task', async ({
  page,
}) => {
  await openTask(page);
  const workspace = page.locator('#job-workspace-pane');
  await openWorkspace(page, 'Changes');
  await page.goBack();
  await expect(workspace).toBeHidden();
  expect(path(page)).toBe('/source');

  await button(page, 'Add to message').tap();
  const sheet = page.getByRole('dialog');
  await sheet.getByRole('button', { name: /^Model/ }).tap();
  await page.goBack();
  await expect(page.getByRole('dialog', { name: 'Add to message' })).toBeVisible();
  await page.goBack();
  await expect(sheet).toBeHidden();
  expect(path(page)).toBe('/source');

  await page.goBack();
  await expect.poll(() => path(page)).toBe('/');
  await expect(page.locator('#new-task-prompt')).toBeVisible();
});

test('leaves the task with one press after things were closed by their own buttons', async ({
  page,
}) => {
  await openTask(page);
  for (const _ of [1, 2]) {
    await button(page, 'Add to message').tap();
    await button(page, 'Close').tap();
    await expect(page.getByRole('dialog')).toBeHidden();
  }
  await page.goBack();
  await expect.poll(() => path(page)).toBe('/');
});

/** New task, come to from a task. */
async function openNewTask(page: Page) {
  await page.goto('/source');
  await expect(messageBox(page)).toBeVisible();
  await openList(page);
  await list(page).getByRole('link', { name: 'New task', exact: true }).tap();
  await expect(page.locator('#new-task-prompt')).toBeVisible();
  await expect(page.getByRole('button', { name: /^Project:/ })).toBeVisible();
  expect(path(page)).toBe('/');
}

for (const [what, name, opened] of [
  ['Add to message', /^Add to message$/, 'menu'],
  ['Agent, model and reasoning', /^Agent, model/, 'dialog'],
  ['Project', /^Project:/, 'dialog'],
] as const)
  test(`closes what “${what}” opens on New task, and leaves with one press once it is closed`, async ({
    page,
  }) => {
    await openNewTask(page);
    const popup = page.getByRole(opened);
    const opener = page.getByRole('button', { name });
    await opener.tap();
    await expect(popup).toBeVisible();
    await page.goBack();
    await expect(popup).toBeHidden();
    await expect(opener).toBeFocused();
    expect(path(page)).toBe('/');

    for (const _ of [1, 2]) {
      await opener.tap();
      await expect(popup).toBeVisible();
      await opener.tap();
      await expect(popup).toBeHidden();
    }
    await page.goBack();
    await expect.poll(() => path(page)).toBe('/source');
    await expect(page.getByRole('heading', { name: 'Source conversation' })).toBeVisible();
  });

test('closes a menu’s submenu, the menu and the list under it, one for each press', async ({
  page,
}) => {
  await openNewTask(page);
  await button(page, 'Add to message').tap();
  await page.getByRole('menuitem', { name: /^MCP servers/ }).tap();
  await expect(page.getByRole('dialog', { name: 'MCP servers' })).toBeVisible();
  await page.goBack();
  await expect(page.getByRole('menu', { name: 'Add to message' })).toBeVisible();
  await page.goBack();
  await expect(page.getByRole('menu')).toBeHidden();

  await openList(page);
  await settled(page.locator('body'));
  await list(page)
    .getByRole('button', { name: /^Account menu/ })
    .tap();
  const account = page.getByRole('menu', { name: 'Account menu', exact: true });
  await account.getByRole('menuitem', { name: 'Appearance' }).tap();
  const appearance = page.getByRole('menu', { name: 'Appearance' });
  await expect(appearance).toBeVisible();
  await page.goBack();
  await expect(appearance).toBeHidden();
  await expect(account).toBeVisible();
  await page.goBack();
  await expect(account).toBeHidden();
  await expect(list(page)).toBeVisible();
  await page.goBack();
  await expect(list(page)).toBeHidden();
  expect(path(page)).toBe('/');
  await page.goBack();
  await expect.poll(() => path(page)).toBe('/source');
});

test('a page chosen in the account menu goes back to the page before with one press', async ({
  page,
}) => {
  await routeOwnerUsage(page);
  await openNewTask(page);
  await openList(page);
  await settled(page.locator('body'));
  await list(page)
    .getByRole('button', { name: /^Account menu/ })
    .tap();
  await page.getByRole('menuitem', { name: 'Usage' }).tap();
  await expect.poll(() => path(page)).toBe('/usage');
  await page.goBack();
  await expect.poll(() => path(page)).toBe('/');
  await expect(page.locator('#new-task-prompt')).toBeVisible();
  await page.goBack();
  await expect.poll(() => path(page)).toBe('/source');
});

test('closes the task list, and a task opened from it goes back to the page before', async ({
  page,
}) => {
  await openTask(page);
  await openList(page);
  await expect(list(page)).toBeVisible();
  await page.goBack();
  await expect(list(page)).toBeHidden();
  await expect(messageBox(page)).toBeVisible();

  await openList(page);
  await list(page)
    .getByRole('link', { name: /^Other conversation/ })
    .tap();
  await expect.poll(() => path(page)).toBe('/other');
  await page.goBack();
  await expect.poll(() => path(page)).toBe('/source');
  await expect(page.getByRole('heading', { name: 'Source conversation' })).toBeVisible();
  await page.goBack();
  await expect.poll(() => path(page)).toBe('/');
});

test('goes from a step to the trajectory, and from there to the chat', async ({ page }) => {
  await openTask(page);
  await openView(page, 'trajectory');
  // The chat's own row of the step is under the page.
  await page
    .locator('[data-side-pane="view"]')
    .getByRole('button', { name: /pytest/ })
    .first()
    .tap();
  const inspector = page.locator('#job-inspector-pane');
  await expect(inspector).toBeVisible();
  await page.goBack();
  await expect(inspector).toBeHidden();
  await expect(page.getByRole('heading', { level: 1, name: 'trajectory' })).toBeVisible();
  await page.goBack();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Source conversation');
  await expect(taskActions(page)).toBeFocused();
  expect(path(page)).toBe('/source');
});

test('closes a note in a step’s details, and stays on the step that was chosen last', async ({
  page,
  request,
}) => {
  // A measured time has a note on how it was measured.
  const spans = STEPS.spans.map((span) => ({ ...span, clock: 'exact' }));
  await configure(request, { attempts: [{ ...STEPS, spans }] });
  await openTask(page);
  await openView(page, 'trajectory');
  await page
    .locator('[data-side-pane="view"] [data-list-row]')
    .filter({ hasText: 'None left' })
    .first()
    .tap();
  const inspector = page.locator('#job-inspector-pane');
  const title = inspector.getByRole('heading', { level: 2 });
  const note = page.getByRole('dialog', { name: 'About Timing source' });
  const openNote = async () => {
    await inspector.getByRole('tab', { name: 'Timing' }).tap();
    await inspector.getByRole('button', { name: 'About Timing source' }).tap();
    await expect(note).toBeVisible();
  };
  await expect(title).toHaveText('Agent');
  const hash = () => new URL(page.url()).hash;
  const agent = hash();
  await openNote();
  await title.tap();
  await expect(note).toBeHidden();

  await inspector.getByRole('tab', { name: 'Summary' }).tap();
  await inspector.getByRole('button', { name: /Grep/ }).tap();
  await expect(title).toHaveText('Grep');
  const grep = hash();
  expect(grep).not.toBe(agent);
  await openNote();
  await page.goBack();
  await expect(note).toBeHidden();
  await settled(page.locator('body'));
  await expect(title).toHaveText('Grep');
  expect(hash()).toBe(grep);

  await page.goBack();
  await expect(inspector).toBeHidden();
  expect(hash()).toBe('');
});

test('spends one press on all that was closed in a new tab, which has no page before', async ({
  page,
}) => {
  await page.goto('/source');
  await expect(messageBox(page)).toBeVisible();
  const opened = page.waitForEvent('popup');
  await page.evaluate(() => void window.open('/', '_blank'));
  const tab = await opened;
  await expect(tab.locator('#new-task-prompt')).toBeVisible();
  expect(await tab.evaluate(() => window.history.length)).toBe(1);
  await openList(tab);
  await settled(tab.locator('body'));
  await list(tab)
    .getByRole('button', { name: /^Account menu/ })
    .tap();
  await tab.getByRole('menuitem', { name: 'Appearance' }).tap();
  await expect(tab.getByRole('menu', { name: 'Appearance' })).toBeVisible();
  // Beside the list and below the menus: both menus, and then the list.
  await tab.touchscreen.tap(385, 600);
  await expect(tab.getByRole('menu')).toHaveCount(0);
  if (await list(tab).isVisible()) await tab.touchscreen.tap(385, 600);
  await expect(list(tab)).toBeHidden();
  await tab.evaluate(() => window.history.back());
  await expect.poll(() => tab.evaluate(() => window.history.state.openOver.depth)).toBe(0);
  expect(path(tab)).toBe('/');
});

test('does not go back to a task archived from the task list', async ({ page }) => {
  await page.route('**/api/v1/tasks/source', (route) => {
    if (route.request().method() !== 'PATCH') return route.fallback();
    return route.fulfill({
      json: { thread_id: 'thread-source', archived: true, archived_at: new Date().toISOString() },
    });
  });
  await page.goto('/other');
  await openList(page);
  await list(page)
    .getByRole('link', { name: /^Source conversation/ })
    .tap();
  await expect.poll(() => path(page)).toBe('/source');
  await openList(page);
  await settled(page.locator('body'));
  await holdDown(page, list(page).getByRole('link', { name: /^Source conversation/ }));
  await page.getByRole('menuitem', { name: 'Archive task' }).tap();
  await expect.poll(() => path(page)).toBe('/');
  await page.goBack();
  await expect.poll(() => path(page)).toBe('/other');
  await expect(page.getByRole('heading', { name: 'Other conversation' })).toBeVisible();
});
