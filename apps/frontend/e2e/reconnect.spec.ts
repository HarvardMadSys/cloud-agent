import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// The control plane restarting, as a browser sees it: for a while the edge
// answers every API request with a 502 page of its own. The reads that fail
// keep what they show without an error of their own, the shell says once,
// over the page, that it is reconnecting, and nothing on the page moves.
async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

/** Every API request answered by the edge, not the control plane, until `end` is called. */
async function outage(page: Page) {
  const edge = (route: Parameters<Parameters<Page['route']>[1]>[0]) =>
    route.fulfill({
      status: 502,
      contentType: 'text/html',
      body: '<html><body><h1>502 Bad Gateway</h1></body></html>',
    });
  await page.route('**/api/**', edge);
  return { end: () => page.unroute('**/api/**', edge) };
}

/** How opaque `locator` shows: its own opacity times that of everything around it. */
function seen(locator: Locator) {
  return locator.evaluate((node) => {
    let opacity = 1;
    for (let at: Element | null = node; at; at = at.parentElement)
      opacity *= Number(getComputedStyle(at).opacity);
    return Math.round(opacity * 100) / 100;
  });
}

/** What the running turn's agent said, which the page shows until it reads again. */
const SAID = 'I will run the loop and watch its output.';

/** One of the running turn's stored events, recorded 30 seconds ago. */
function runEvent(id: number, eventType: string, payload: Record<string, unknown>) {
  return {
    id,
    attempt_id: 1,
    seq: id,
    event_type: eventType,
    payload,
    created_at: new Date(Date.now() - 30_000).toISOString(),
    job_id: 'source',
    turn_no: 1,
  };
}

/** Each error the task list, the page and the composer used to show of their own. */
const OWN_ERRORS = [
  'Could not load tasks',
  /could not load projects/i,
  /Refresh failed/,
  'Could not check for questions.',
  /could not load (this|the) task/i,
];

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

test('an outage shows one notice over the page, dims the task list in place, and clears once the server answers', async ({
  page,
}) => {
  // Waits that double up to 15 s, after the 5 quiet seconds.
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 1046, height: 685 });
  await page.goto('/source');
  const source = page.getByRole('link', { name: 'Source conversation', exact: true });
  const other = page.getByRole('link', { name: 'Other conversation', exact: true });
  const workspace = page.locator('#agents-workspace');
  await expect(source).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Add a follow-up' })).toBeVisible();
  const rowBefore = await source.boundingBox();
  const workspaceBefore = await workspace.boundingBox();

  const edge = await outage(page);
  // Opening another task reads it, and with the change stream down reads the
  // task list and its projects again: every one of them goes unanswered.
  await other.click();
  await expect(page).toHaveURL(/\/other$/);
  const notice = page.getByText('Reconnecting…', { exact: true });
  await expect(notice).toBeVisible();
  await expect(notice).toHaveCount(1);
  for (const error of OWN_ERRORS) await expect(page.getByText(error)).toHaveCount(0);
  await expect(page.locator('#agents-sidebar, #agents-workspace').getByRole('alert')).toHaveCount(
    0,
  );
  // The rows read last stay, dimmed, where they were; nothing pushed the page down.
  await expect(source).toBeVisible();
  expect(await source.boundingBox()).toEqual(rowBefore);
  expect(await workspace.boundingBox()).toEqual(workspaceBefore);
  await expect.poll(() => seen(source)).toBe(0.6);
  // The page is still loading the task: it shows nothing stale to dim.
  expect(await seen(workspace)).toBe(1);
  // Over the page, just under the header.
  const header = (await page.getByRole('banner').boundingBox())!;
  const shown = (await notice.boundingBox())!;
  expect(shown.y).toBeGreaterThanOrEqual(header.y + header.height);
  expect(shown.y + shown.height).toBeLessThan(header.y + header.height + 48);

  await edge.end();
  await expect(notice).toHaveCount(0, { timeout: 30_000 });
  await expect(page.getByRole('textbox', { name: 'Add a follow-up' })).toBeVisible();
  await expect.poll(() => seen(source)).toBe(1);
  for (const error of OWN_ERRORS) await expect(page.getByText(error)).toHaveCount(0);
});

test('with a task on screen, an outage dims what the task showed and not its header or composer', async ({
  context,
  page,
  request,
}) => {
  test.setTimeout(60_000);
  // A running turn: the page asks for its questions every few seconds once the
  // change stream is down, so the outage is noticed without a click.
  const running = {
    jobs: { source: { state: 'running', conversation_state: 'running', current_attempt_id: 1 } },
    threadEvents: { source: [runEvent(1, 'message', { text: SAID })] },
  };
  expect((await request.post('/__fixture/config', { data: running })).ok()).toBe(true);
  await page.setViewportSize({ width: 1046, height: 685 });
  await page.goto('/source');
  const transcript = page
    .getByRole('region', { name: 'Task progress' })
    .getByText(SAID, { exact: true });
  const composer = page.getByRole('textbox', { name: 'Add a follow-up' });
  const title = page.locator('#agents-workspace header').getByText('Source conversation', {
    exact: true,
  });
  await expect(transcript).toBeVisible();
  await expect(composer).toBeVisible();
  await expect(title).toBeVisible();

  // The network goes away: the change stream drops, and the reads that stand in
  // for it, and the liveness check, get no answer.
  await context.setOffline(true);
  const notice = page.getByText('Reconnecting…', { exact: true });
  await expect(notice).toBeVisible({ timeout: 30_000 });
  for (const error of OWN_ERRORS) await expect(page.getByText(error)).toHaveCount(0);
  await expect.poll(() => seen(transcript)).toBe(0.6);
  expect(await seen(composer)).toBe(1);
  expect(await seen(title)).toBe(1);
  // The owner can still type into the composer.
  await composer.fill('Sent once it is back');
  await expect(composer).toHaveValue('Sent once it is back');
  // A row's menu is not portaled. It reaches over the task pane, and the
  // dimmed list still draws it above the pane.
  const list = (await page.locator('#agents-sidebar').boundingBox())!;
  await page.getByRole('link', { name: 'Other conversation', exact: true }).hover();
  await page
    .getByRole('button', { name: 'More actions for Other conversation', exact: true })
    .click();
  const menu = page.getByRole('menu', { name: 'More actions for Other conversation' });
  await expect(menu).toBeVisible();
  const shown = (await menu.boundingBox())!;
  const over = { x: list.x + list.width + 8, y: shown.y + shown.height / 2 };
  expect(shown.x + shown.width).toBeGreaterThan(over.x);
  expect(
    await page.evaluate(
      ({ x, y }) => Boolean(document.elementFromPoint(x, y)?.closest('[role="menu"]')),
      over,
    ),
  ).toBe(true);
  await page.keyboard.press('Escape');
  await expect(menu).toHaveCount(0);

  await context.setOffline(false);
  await expect(notice).toHaveCount(0, { timeout: 30_000 });
  await expect.poll(() => seen(transcript)).toBe(1);
  await expect(composer).toHaveValue('Sent once it is back');
});
