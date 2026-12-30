import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { configure, noUnknownCalls, openTaskSheet, openWorkspace, taskActions } from './fixture';
import { expect, test } from './network-change';
import { routeSettings } from './settingsFixtures';
import { routeOwnerUsage } from './usageFixtures';

test.afterEach(noUnknownCalls);

test('while a task is deleted, the pressed button keeps its colour and Cancel greys', async ({
  page,
}) => {
  await page.route('**/api/v1/agent/sessions/delete', () => {}); // Never answered.
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  const sidebar = page.locator('#agents-sidebar');
  await sidebar.getByRole('link', { name: 'Other conversation', exact: true }).hover();
  await sidebar
    .getByRole('button', { name: 'More actions for Other conversation', exact: true })
    .click();
  await page.getByRole('menuitem', { name: 'Permanently delete…', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Permanently delete this task?' });
  const cancel = dialog.getByRole('button', { name: 'Cancel', exact: true });
  const remove = dialog.getByRole('button', { name: 'Permanently delete 1 task', exact: true });
  await expect(cancel).toHaveCSS('opacity', '1');
  const red = await remove.evaluate((button) => getComputedStyle(button).backgroundColor);

  await remove.click();
  const deleting = dialog.getByRole('button', { name: 'Deleting…', exact: true });
  await expect(deleting).toBeFocused();
  await expect(deleting).toHaveCSS('background-color', red);
  await expect(cancel).toHaveCSS('opacity', '0.5');
});

test('Enter in a field sends nothing more while its form’s button waits', async ({ page }) => {
  await routeSettings(page);
  let sent = 0;
  await page.route('**/api/v1/agent/memories**', (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    sent += 1; // Never answered.
  });
  await page.goto('/settings/memory');
  const field = page.getByRole('textbox', { name: 'New memory', exact: true });
  await field.fill('Tests run with pnpm.');
  await field.press('Enter');
  const add = page
    .locator('form', { has: field })
    .getByRole('button', { name: 'Add', exact: true });
  await expect(add).toHaveAttribute('aria-disabled', 'true');
  await expect(field).toBeFocused();
  await field.press('Enter');
  await field.press('Enter');
  await expect(field).toHaveValue('Tests run with pnpm.');
  await expect(page).toHaveURL(/\/settings\/memory$/);
  expect(sent).toBe(1);
});

/** Once its colours and its size have stopped changing. */
async function settled(button: Locator, ...properties: string[]) {
  return button.evaluate(async (element, names) => {
    await Promise.allSettled(element.getAnimations().map((animation) => animation.finished));
    const style = getComputedStyle(element);
    return names.map((name) => style.getPropertyValue(name));
  }, properties);
}

/** A stopped run, with Retry to press and Watch PR held, and an icon button. */
async function stoppedRun(page: Page, request: APIRequestContext) {
  const pullRequest = { published_pr_url: 'https://github.com/fixture/repository/pull/1' };
  await configure(request, { jobs: { source: { state: 'cancelled', ...pullRequest } } });
  await page.goto('/source');
  const transcript = page.getByRole('region', { name: 'Task progress' });
  const retry = transcript.getByRole('button', { name: 'Retry', exact: true });
  const watch = transcript.getByRole('button', { name: 'Watch PR and merge' });
  await expect(retry).toBeEnabled();
  await expect(watch).toBeDisabled();
  return { retry, watch, icon: page.locator('button.ui-icon-button.ui-button-held').first() };
}

/** As `Button` and `IconButton` mark it while something else has to end first. */
const hold = (button: Locator) =>
  button.evaluate((element) => {
    element.classList.add('ui-button-held');
    element.setAttribute('aria-disabled', 'true');
  });

/** As a control marks itself while it waits, with the classes it has. */
const wait = (control: Locator) =>
  control.evaluate((element) => element.setAttribute('aria-disabled', 'true'));

/** A running task with a message in line and a side chat. */
async function runningTask(page: Page, request: APIRequestContext) {
  await configure(request, {
    jobs: { source: { state: 'running', conversation_state: 'running', finished_at: null } },
  });
  const thread = { thread_id: 'thread-source', latest_job_id: 'source', latest_turn_no: 1 };
  const message = {
    id: 'apmsg_1',
    position: 1,
    state: 'queued',
    revision: 1,
    prompt: 'Then lint.',
  };
  await page.route('**/api/v1/agent/threads/thread-source/messages', (route) =>
    route.fulfill({
      json: {
        ...thread,
        pending_messages: [{ thread_id: 'thread-source', ...message }],
        queue_paused_reason: null,
        latest_job_state: 'running',
        mid_turn_input_supported: true,
      },
    }),
  );
  const side = { thread_id: 'side', job_id: 'side-job', first_message: 'Why?', sandbox_id: 'box' };
  await page.route('**/api/v1/agent/threads/*/side-chats', (route) =>
    route.fulfill({
      json: {
        side_chats: [
          {
            ...side,
            state: 'succeeded',
            fork_anchor_job_id: 'source',
            last_activity_at: '2026-12-29T10:00:00Z',
          },
        ],
      },
    }),
  );
  await page.goto('/source');
}

test('a control that waits does not answer the pointer', async ({ page, request }) => {
  await runningTask(page, request);
  await openWorkspace(page, 'Changes');
  const answers = async (control: Locator) => {
    const look = () => settled(control, 'color', 'background-color');
    await page.mouse.move(0, 0);
    const rest = await look();
    await control.hover();
    await expect(control.and(page.locator(':hover'))).toHaveCount(1);
    return String(await look()) !== String(rest);
  };
  const queue = page.getByTestId('pending-message-queue');
  const pane = page.locator('#job-workspace-pane');
  for (const control of [
    queue.getByRole('button', { name: 'Delete queued message' }),
    pane.getByRole('button', { name: 'Refresh', exact: true }),
  ]) {
    expect(await answers(control)).toBe(true);
    await wait(control);
    expect(await answers(control)).toBe(false);
  }
  // An icon that turns red.
  await page.getByRole('button', { name: 'Side chats', exact: true }).click();
  const remove = page.getByRole('menuitem', { name: /^Delete/ });
  expect(await answers(remove)).toBe(true);
  await wait(remove);
  expect(await answers(remove)).toBe(false);
});

test('a held button does not give way under a press', async ({ page, request }) => {
  const { retry, watch, icon } = await stoppedRun(page, request);
  const pressed = async (button: Locator, ...properties: string[]) => {
    // Not by force: the outline of a task just opened may still lie over it, and take the press.
    await button.hover();
    await page.mouse.down();
    await expect(button.and(page.locator(':active'))).toHaveCount(1);
    const style = await settled(button, ...properties);
    // Let go beside it, so that nothing is pressed.
    await page.mouse.move(0, 0);
    await page.mouse.up();
    return style;
  };
  for (const button of [retry, icon])
    expect(await pressed(button, 'transform')).not.toEqual(['none']);
  await hold(icon);
  for (const button of [watch, icon]) expect(await pressed(button, 'transform')).toEqual(['none']);

  // Without motion a press is a tint.
  await page.emulateMedia({ reducedMotion: 'reduce' });
  expect(await pressed(icon, 'background-image')).toEqual(['none']);
});

test.describe('with forced colours', () => {
  test.use({ forcedColors: 'active' });

  /** Held in the way given, a control changes its ink, to the one of a disabled control. */
  async function greysAsDisabled(control: Locator, held: typeof hold) {
    const inks = () => settled(control, 'color', 'border-top-color');
    await control.evaluate((element) => element.setAttribute('aria-disabled', 'false'));
    const ready = await inks();
    await held(control);
    const grey = await inks();
    expect(grey).not.toEqual(ready);
    await control.evaluate((element) => {
      element.setAttribute('aria-disabled', 'false');
      element.toggleAttribute('disabled', true);
    });
    expect(await inks()).toEqual(grey);
  }

  test('a held button has the grey of a disabled one', async ({ page, request }) => {
    const { retry, watch, icon } = await stoppedRun(page, request);
    for (const button of [retry, watch, icon]) await greysAsDisabled(button, hold);
  });

  test('so has a row of a menu', async ({ page }) => {
    await page.goto('/source');
    await taskActions(page).click();
    await greysAsDisabled(page.getByRole('menuitem', { name: 'Download log' }), wait);
  });

  test('a switch has a line round its track and its thumb, and the open row its bar', async ({
    page,
  }) => {
    await routeOwnerUsage(page);
    await page.goto('/usage');
    const toggle = page.getByRole('switch', { name: 'Group by project' });
    const lines = () =>
      toggle
        .locator('span')
        .evaluateAll((parts) => parts.map((part) => getComputedStyle(part).outlineStyle));
    await expect.poll(lines).toEqual(['solid', 'solid']);

    await page.goto('/source');
    const bar = page.locator('[data-active-row-bar]');
    await expect(bar).toHaveCount(1);
    const inks = await bar.evaluate((element) => {
      const drawn = getComputedStyle(element).backgroundColor;
      element.style.backgroundColor = 'Highlight';
      return { drawn, highlight: getComputedStyle(element).backgroundColor };
    });
    expect(inks.drawn).toBe(inks.highlight);
  });

  test.describe('on a phone', () => {
    test.use({ viewport: { width: 393, height: 720 }, isMobile: true, hasTouch: true });

    test('so has a row of a sheet', async ({ page }) => {
      await page.goto('/source');
      const sheet = await openTaskSheet(page);
      await greysAsDisabled(sheet.getByRole('button', { name: 'Download log' }), wait);
    });
  });
});
