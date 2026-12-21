import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// A message sent into a running turn is marked with the step it arrived
// during, on its Trajectory row and over its Chat bubble. Only a browser lays
// either out: on a narrow row the mark gives way to the message, and a mark
// wider than a short message does not widen its bubble.

function stored(id: number, event_type: string, payload: Record<string, unknown>) {
  return {
    id,
    attempt_id: 1,
    seq: id,
    event_type,
    payload,
    created_at: '2026-10-17T00:00:00Z',
    job_id: 'source',
    turn_no: 1,
  };
}

/** Eleven commands and then the message: the prompt is step 1, so it arrived during step 12. */
function storedEvents(text: string) {
  const commands = Array.from({ length: 11 }, (_, index) =>
    stored(index + 1, 'tool_use', {
      id: `call_${index + 1}`,
      name: 'Bash',
      input: { command: `make part-${index + 1}` },
      output: 'ok',
      native_tool_status: 'completed',
    }),
  );
  return [
    ...commands,
    stored(12, 'user_message', { text, pending_message_id: 'apmsg_1' }),
    stored(13, 'message', { text: 'Done.' }),
  ];
}

const LONG = 'Also run the linter and the type check before you finish.';
const MARK = 'Steer · during step 12';

async function open(page: Page, request: APIRequestContext, text: string) {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  const config = { threadEvents: { source: storedEvents(text) } };
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
  await page.goto('/source');
}

async function steerRow(page: Page): Promise<Locator> {
  await page.getByRole('button', { name: 'trajectory', exact: true }).click();
  const row = page.locator('[data-step-key^="steer:"]');
  await expect(row).toBeVisible();
  return row;
}

/** Whether the element's text is cut short, so it ends in an ellipsis. */
function cutShort(element: Locator) {
  return element.evaluate((node) => node.scrollWidth > node.clientWidth);
}

test.afterEach(async ({ request }) => {
  expect((await (await request.get('/__fixture/state')).json()).unknown).toEqual([]);
});

test('on a 320px screen the mark gives way to the message on its trajectory row', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 320, height: 1400 });
  await open(page, request, LONG);
  const row = await steerRow(page);
  const badge = row.locator('[data-steer-badge]');
  await expect(badge).toHaveText(MARK);
  await expect(badge).toHaveAttribute(
    'title',
    "Sent while the turn ran. It arrived during step 12 of the turn's trajectory.",
  );
  const message = row.getByText(LONG);
  const [rowBox, badgeBox, messageBox] = await Promise.all(
    [row, badge, message].map((element) => element.boundingBox()),
  );
  if (!rowBox || !badgeBox || !messageBox) throw new Error('Not laid out: the steer row');
  // The mark takes at most two fifths of the row, and the message keeps room.
  expect(await cutShort(badge)).toBe(true);
  expect(badgeBox.width).toBeLessThanOrEqual(rowBox.width * 0.4 + 0.5);
  expect(messageBox.width).toBeGreaterThanOrEqual(56);
  expect(messageBox.x).toBeGreaterThanOrEqual(badgeBox.x + badgeBox.width);
  expect(await row.evaluate((node) => node.scrollWidth <= node.clientWidth)).toBe(true);
});

test('on a laptop screen the mark shows whole on its trajectory row', async ({ page, request }) => {
  await page.setViewportSize({ width: 1046, height: 1100 });
  await open(page, request, LONG);
  const badge = (await steerRow(page)).locator('[data-steer-badge]');
  await expect(badge).toHaveText(MARK);
  expect(await cutShort(badge)).toBe(false);
});

test('a short message’s bubble stays as wide as what was sent', async ({ page, request }) => {
  await page.setViewportSize({ width: 1046, height: 685 });
  await open(page, request, 'Lint too.');
  const badge = page.locator('[data-steer-badge]');
  await expect(badge).toHaveText(MARK);
  await expect(badge).toBeVisible();
  const bubble = page
    .getByText('Lint too.')
    .locator('xpath=ancestor::div[contains(@class, "rounded-2xl")][1]');
  const [badgeBox, bubbleBox] = await Promise.all([badge.boundingBox(), bubble.boundingBox()]);
  if (!badgeBox || !bubbleBox) throw new Error('Not laid out: the steer bubble');
  expect(bubbleBox.width).toBeLessThan(badgeBox.width);
  // Both end at the transcript's right edge, the mark over the bubble.
  expect(Math.abs(bubbleBox.x + bubbleBox.width - (badgeBox.x + badgeBox.width))).toBeLessThan(1);
  expect(badgeBox.y + badgeBox.height).toBeLessThanOrEqual(bubbleBox.y);
});
