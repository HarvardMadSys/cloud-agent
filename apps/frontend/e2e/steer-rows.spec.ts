import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { chooseLevel, foldLine, stepRows, workLines } from './chatLevels';
import { configure, noUnknownCalls, openView } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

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

/** The prompt is step 1, so the message arrived during step 12. */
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
/** Chat has a count of its own, so there the mark says whose number it is. */
const CHAT_MARK = 'Steer · Trajectory step 12';

async function open(page: Page, request: APIRequestContext, text: string) {
  const config = { threadEvents: { source: storedEvents(text) } };
  await configure(request, config);
  await page.goto('/source');
}

async function steerRow(page: Page): Promise<Locator> {
  await openView(page, 'trajectory');
  const row = page.locator('[data-step-key^="steer:"]');
  await expect(row).toBeVisible();
  return row;
}

function cutShort(element: Locator) {
  return element.evaluate((node) => node.scrollWidth > node.clientWidth);
}

test.afterEach(noUnknownCalls);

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
    'Sent while the turn ran. It arrived during step 12 of the turn’s trajectory.',
  );
  const message = row.getByText(LONG);
  // Its page slides in from the right, and the places are read one after the other.
  await settled(page.locator('body'));
  const [rowBox, badgeBox, messageBox] = await Promise.all(
    [row, badge, message].map((element) => element.boundingBox()),
  );
  if (!rowBox || !badgeBox || !messageBox) throw new Error('Not laid out: the steer row');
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
  await expect(badge).toHaveText(CHAT_MARK);
  await expect(badge).toBeVisible();
  const bubble = page
    .getByText('Lint too.')
    .locator('xpath=ancestor::div[contains(@class, "rounded-2xl")][1]');
  const [badgeBox, bubbleBox] = await Promise.all([badge.boundingBox(), bubble.boundingBox()]);
  if (!badgeBox || !bubbleBox) throw new Error('Not laid out: the steer bubble');
  expect(bubbleBox.width).toBeLessThan(badgeBox.width);
  expect(Math.abs(bubbleBox.x + bubbleBox.width - (badgeBox.x + badgeBox.width))).toBeLessThan(1);
  expect(badgeBox.y + badgeBox.height).toBeLessThanOrEqual(bubbleBox.y);
});

test('a message sent while the turn ran stays in view when Compact folds the work before it', async ({
  page,
  request,
}) => {
  await open(page, request, LONG);
  await expect(stepRows(page)).toHaveCount(5);
  await expect(foldLine(page)).toHaveText('6 more steps');
  await chooseLevel(page, 'Compact');
  await expect(workLines(page)).toHaveText(['11 steps']);
  await expect(page.locator('[data-steer-badge]')).toHaveText(CHAT_MARK);
  await expect(page.getByText(LONG, { exact: true })).toBeVisible();
  await expect(page.getByText('Done.', { exact: true })).toBeVisible();
});
