import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Icon buttons name themselves in a tooltip. When one shows depends on the
// browser's own pointer types and focus heuristic, and Escape on a task page
// also stops the run, so both are checked in a real browser on a running task.

test.use({ viewport: { width: 884, height: 685 } });

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await (await request.get('/__fixture/state')).json()).unknown).toEqual([]);
});

/** Opens the fixture's first task as running, able to take a steered message; returns its Stops. */
async function runningTask(page: Page, request: APIRequestContext) {
  const job = await (await request.get('/api/v1/agent/jobs/source')).json();
  const thread = await (await request.get('/api/v1/agent/jobs/source/thread')).json();
  const queue = await (await request.get(`/api/v1/agent/threads/${job.thread_id}/messages`)).json();
  const running = { ...job, state: 'running', conversation_state: 'running' };
  const stops: string[] = [];
  await page.route(/\/api\/v1\/agent\/jobs\/source(\?|$)/, (route) =>
    route.fulfill({ json: running }),
  );
  await page.route(/\/api\/v1\/agent\/jobs\/source\/thread(\?|$)/, (route) =>
    route.fulfill({ json: { ...thread, jobs: [running] } }),
  );
  const steerable = { ...queue, latest_job_state: 'running', mid_turn_input_supported: true };
  await page.route(`**/api/v1/agent/threads/${job.thread_id}/messages`, (route) => {
    if (route.request().method() !== 'GET') return route.continue();
    return route.fulfill({ json: steerable });
  });
  await page.route('**/api/v1/agent/jobs/source/cancel', (route) => {
    stops.push(route.request().method());
    return route.fulfill({ json: { id: 'source', state: 'running', cancel_requested: true } });
  });
  await page.goto('/source');
  await expect(page.getByRole('button', { name: 'Steer now', exact: true })).toBeVisible();
  return stops;
}

function tooltip(page: Page, text: string) {
  return page.locator('[role="tooltip"]').filter({ hasText: text });
}

/** Milliseconds from the pointer entering `button` to its tooltip showing. */
async function hoverDelay(page: Page, button: Locator, text: string) {
  await button.evaluate((element, label) => {
    const record = window as unknown as { entered?: number; shown?: number };
    element.addEventListener('pointerenter', () => (record.entered = performance.now()), {
      once: true,
    });
    new MutationObserver((_, observer) => {
      const tip = [...document.querySelectorAll<HTMLElement>('[role="tooltip"]')].find(
        (candidate) => !candidate.hidden && candidate.textContent === label,
      );
      if (!tip) return;
      record.shown = performance.now();
      observer.disconnect();
    }).observe(document.body, { subtree: true, childList: true, attributes: true });
  }, text);
  await button.hover();
  await expect(tooltip(page, text)).toBeVisible();
  return page.evaluate(() => {
    const record = window as unknown as { entered: number; shown: number };
    return record.shown - record.entered;
  });
}

test('a hovered icon button names itself after half a second, beside it and on screen', async ({
  page,
  request,
}) => {
  await runningTask(page, request);
  const workspace = page.getByRole('button', { name: 'Open workspace', exact: true });

  expect(await hoverDelay(page, workspace, 'Open workspace (Ctrl + J)')).toBeGreaterThan(450);
  const tip = tooltip(page, 'Open workspace (Ctrl + J)');
  const [button, box] = [await workspace.boundingBox(), await tip.boundingBox()];
  // Below the header button, and moved in from the window's right edge.
  expect(box!.y).toBeGreaterThanOrEqual(button!.y + button!.height);
  expect(box!.y).toBeLessThan(button!.y + button!.height + 12);
  expect(box!.x + box!.width).toBeLessThanOrEqual(884 - 8);
  await expect(workspace).not.toHaveAttribute('title');

  // Moving to the next button shows its tooltip without the wait.
  await page.getByRole('button', { name: 'Task actions', exact: true }).hover();
  await expect(tooltip(page, 'Task actions')).toBeVisible({ timeout: 300 });
  await expect(tip).toBeHidden();

  // In the composer, at the bottom of the window, it opens above the button.
  const steer = page.getByRole('button', { name: 'Steer now', exact: true });
  await page.getByLabel('Add a follow-up', { exact: true }).fill('Use the new API instead');
  await page.mouse.move(0, 400);
  await expect(tooltip(page, 'Task actions')).toBeHidden();
  await steer.hover();
  const steerTip = tooltip(page, 'Redirect the agent now');
  await expect(steerTip).toBeVisible();
  const [steerBox, steerTipBox] = [await steer.boundingBox(), await steerTip.boundingBox()];
  expect(steerTipBox!.y + steerTipBox!.height).toBeLessThanOrEqual(steerBox!.y);
});

test('Escape hides the tooltip and keeps the run; the next Escape stops it', async ({
  page,
  request,
}) => {
  const stops = await runningTask(page, request);
  const workspace = page.getByRole('button', { name: 'Open workspace', exact: true });
  await workspace.hover();
  const tip = tooltip(page, 'Open workspace (Ctrl + J)');
  await expect(tip).toBeVisible();

  await page.keyboard.press('Escape');
  await expect(tip).toBeHidden();
  await expect(page.getByRole('button', { name: /^Stop/ })).toHaveText(/^Stop/);
  // The pointer has not moved: the tooltip stays away until it does.
  await page.waitForTimeout(800);
  await expect(tip).toBeHidden();
  expect(stops).toEqual([]);

  await page.keyboard.press('Escape');
  await expect.poll(() => stops).toEqual(['POST']);
});

test('keyboard focus shows a tooltip at once, and a click shows none', async ({
  page,
  request,
}) => {
  await runningTask(page, request);
  const box = page.getByLabel('Add a follow-up', { exact: true });
  await expect(box).toHaveAttribute('placeholder', 'Add a message for the agent, / for commands');
  await box.click();
  await page.keyboard.press('Tab');
  await expect(page.getByRole('button', { name: 'Add to message', exact: true })).toBeFocused();
  await expect(tooltip(page, 'Add to message')).toBeVisible({ timeout: 300 });
  await page.keyboard.press('Tab');
  const options = page.getByRole('button', { name: 'Prompt options', exact: true });
  await expect(options).toBeFocused();
  await expect(tooltip(page, 'Prompt options')).toBeVisible({ timeout: 300 });
  await expect(tooltip(page, 'Add to message')).toBeHidden();
  // Opening the options takes the tooltip away.
  await page.keyboard.press('Enter');
  await expect(tooltip(page, 'Prompt options')).toBeHidden();
  await expect(page.getByText(/^Continues with Codex/)).toBeVisible();

  // A click focuses the button too, which is not keyboard focus. Checked
  // before the hover delay could show a tooltip for the pointer resting there.
  await page.getByRole('button', { name: 'Open workspace', exact: true }).click();
  await page.waitForTimeout(300);
  await expect(page.locator('[role="tooltip"]:visible')).toHaveCount(0);
});

test('a disabled button still describes itself on hover', async ({ page, request }) => {
  await runningTask(page, request);
  // With nothing typed, the composer's Queue button is disabled.
  const queue = page.getByRole('button', { name: 'Queue', exact: true });
  await expect(queue).toBeDisabled();
  await queue.hover();
  await expect(tooltip(page, 'Send after the current run finishes')).toBeVisible();
});

test.describe('on a touch screen', () => {
  test.use({ hasTouch: true });

  test('a tap shows no tooltip', async ({ page, request }) => {
    await runningTask(page, request);
    await page.getByRole('button', { name: 'Prompt options', exact: true }).tap();
    await expect(page.getByText(/^Continues with Codex/)).toBeVisible();
    await page.waitForTimeout(800);
    await expect(page.locator('[role="tooltip"]:visible')).toHaveCount(0);
  });
});
