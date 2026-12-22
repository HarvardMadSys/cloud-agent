import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Only a browser lays out the Trajectory's sticky header, its rows and the
// composer that stays over the list's end, so where a selected row lands is
// measured here: a step the keys or a link select has to be on screen, not
// under the composer. The tall window leaves the list room under the
// execution overview.

/** One stored event of the conversation's first (`source`) or second (`other`) run. */
function stored(id: number, job: 'source' | 'other', type: string, payload: object) {
  const turn = job === 'source' ? 1 : 2;
  const at = new Date(Date.UTC(2026, 11, 20, 10, 0, id)).toISOString();
  return {
    id,
    attempt_id: turn,
    seq: id,
    event_type: type,
    payload,
    created_at: at,
    job_id: job,
    turn_no: turn,
  };
}

/** A call and its result; a failed one says so only in its records. */
function call(
  id: number,
  job: 'source' | 'other',
  callId: string,
  command: string,
  output: string,
  failed = false,
) {
  return [
    stored(id, job, 'tool_use', { id: callId, name: 'Bash', input: { command } }),
    stored(id + 1, job, 'tool_result', { tool_use_id: callId, content: output, is_error: failed }),
  ];
}

/** Two runs of twelve calls; the first fails a pip install, the second a test run. */
function conversation() {
  const events = [stored(1, 'source', 'message', { text: 'Setting up.', usage_id: 'm1' })];
  for (let index = 0; index < 12; index += 1) {
    const failed = index === 3;
    events.push(
      ...call(
        10 + index * 2,
        'source',
        `toolu_${index}`,
        failed ? 'pip install -e .' : `step ${index}`,
        failed ? 'ERROR: No matching distribution' : 'ok',
        failed,
      ),
    );
  }
  events.push(stored(60, 'other', 'message', { text: 'Running the tests.', usage_id: 'm2' }));
  for (let index = 0; index < 12; index += 1) {
    const failed = index === 9;
    events.push(
      ...call(
        70 + index * 2,
        'other',
        `toolu_${index}`,
        failed ? 'pytest -q' : `check ${index}`,
        failed ? '1 failed, 41 passed' : 'ok',
        failed,
      ),
    );
  }
  return events;
}

async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

async function box(locator: Locator) {
  const found = await locator.boundingBox();
  if (!found) throw new Error('Not laid out');
  return found;
}

/** The selected row lies below the list's sticky header and above the composer. */
async function expectOnScreen(page: Page, row: Locator) {
  await expect(row).toHaveAttribute('aria-current', 'true');
  // The row scrolls smoothly into place.
  await expect
    .poll(async () => {
      const { y, height } = await box(row);
      const header = await box(page.getByTestId('trajectory-overview-toolbar'));
      const composer = await box(page.getByRole('textbox', { name: 'Add a follow-up' }));
      return y >= header.y + header.height - 1 && y + height <= composer.y - 8;
    })
    .toBe(true);
}

const row = (page: Page, key: string) => page.locator(`[data-step-key="${key}"]`);

test.use({ viewport: { width: 1046, height: 1100 } });

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  const events = conversation();
  const config = {
    jobs: { other: { thread_id: 'thread-source', turn_no: 2, parent_job_id: 'source' } },
    threadEvents: { source: events, other: events },
  };
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

test('a failed step’s row has a red left edge and tint, and Errors keeps only those', async ({
  page,
}) => {
  await page.goto('/source');
  await page
    .getByRole('navigation', { name: 'Run views' })
    .getByRole('button', { name: 'trajectory' })
    .click();
  const failed = row(page, 'tool:source:1:toolu_3');
  const passed = row(page, 'tool:source:1:toolu_2');

  const edge = await failed.evaluate((element) => getComputedStyle(element).boxShadow);
  expect(edge).toMatch(/rgb\(244, 63, 94\) 3px 0px 0px 0px inset/);
  expect(await passed.evaluate((element) => getComputedStyle(element).boxShadow)).toBe('none');
  expect(await failed.evaluate((element) => getComputedStyle(element).backgroundColor)).not.toBe(
    await passed.evaluate((element) => getComputedStyle(element).backgroundColor),
  );

  await page
    .getByRole('group', { name: 'Show only' })
    .getByRole('button', { name: 'Errors 2' })
    .click();
  await expect(page.locator('[data-step-key]:not([data-context-row])')).toHaveCount(2);
  await expect(page.getByText('2 of 28')).toBeVisible();
});

test('the keys move the selection, keep it above the composer, and put it in the address', async ({
  page,
}) => {
  await page.goto('/source');
  await page
    .getByRole('navigation', { name: 'Run views' })
    .getByRole('button', { name: 'trajectory' })
    .click();
  // The page has moved on to the newest run's address.
  await expect(page).toHaveURL(/\/other$/);
  await expect(row(page, 'tool:other:2:toolu_11')).toBeVisible();

  await page.keyboard.press('e');
  await expectOnScreen(page, row(page, 'tool:source:1:toolu_3'));
  await expect(page).toHaveURL(/\/other#run-1\/step-tool:1:toolu_3$/);

  await page.keyboard.press('e');
  await expectOnScreen(page, row(page, 'tool:other:2:toolu_9'));
  await expect(page).toHaveURL(/#run-2\/step-tool:2:toolu_9$/);

  await page.keyboard.press('j');
  await page.keyboard.press('j');
  await expectOnScreen(page, row(page, 'tool:other:2:toolu_11'));

  await page.keyboard.press('[');
  await expectOnScreen(page, row(page, 'user:source'));
  await page.keyboard.press('k');
  await expect(row(page, 'user:source')).toHaveAttribute('aria-current', 'true');

  // ? lists the keys; Escape closes that list, then the details, then the fragment goes.
  await page.keyboard.press('?');
  const keys = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
  await expect(keys).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(keys).toBeHidden();
  await expect(page.locator('#job-inspector-pane [data-inspector-close]')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.locator('#job-inspector-pane [data-inspector-close]')).toHaveCount(0);
  await expect(page).toHaveURL(/\/other$/);
});

test('a link to a step opens it on screen, from an earlier run’s address too', async ({ page }) => {
  await page.goto('/source#run-2/step-tool:2:toolu_9');

  await expect(page).toHaveURL(/\/other#run-2\/step-tool:2:toolu_9$/);
  await expect(
    page.locator('#job-inspector-pane').getByRole('heading', { name: 'Bash' }),
  ).toBeVisible();
  await expect(
    page.getByRole('navigation', { name: 'Run views' }).getByRole('button', { name: 'trajectory' }),
  ).toHaveAttribute('aria-current', 'page');
  await expectOnScreen(page, row(page, 'tool:other:2:toolu_9'));
});

test('a link to a step the task does not have goes from the address, with a note', async ({
  page,
}) => {
  await page.goto('/source#run-1/step-tool:1:toolu_99');

  await expect(page.getByText('The linked step is not in this task.')).toBeVisible();
  await expect(page).toHaveURL(/\/other$/);
  await expect(page.locator('#job-inspector-pane [data-inspector-close]')).toHaveCount(0);
  // The page read every step before it gave up on the link.
  await expect(page.locator('[data-step-key]')).toHaveCount(28);
});
