import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { chooseLevel, foldLine, stepRows, workLines } from './chatLevels';
import { configure, emitRecords, noUnknownCalls, openView } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';
import { attempt, call, ownerMessage, tells, text } from './turns';

/** The prompt is step 1, so the message arrived during step 12. */
const steeredTurn = (words: string) =>
  attempt([
    ...Array.from({ length: 11 }, (_, index) =>
      call('Bash', { command: `make part-${index + 1}` }, 'ok'),
    ),
    ownerMessage(words),
    text('Done.'),
  ]);

const LONG = 'Also run the linter and the type check before you finish.';
const MARK = 'Steer · during step 12';
/** Chat has a count of its own, so there the mark says whose number it is. */
const CHAT_MARK = 'Steer · Trajectory step 12';

async function open(page: Page, request: APIRequestContext, words: string) {
  await configure(request, { attempts: [steeredTurn(words)] });
  await page.goto('/source');
}

async function steerRow(page: Page): Promise<Locator> {
  await openView(page, 'trajectory');
  const row = page.locator('[data-step-key]').filter({ has: page.locator('[data-steer-badge]') });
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

test('a message that arrives while the page is open has its number as soon as it is there', async ({
  page,
  request,
}) => {
  const calls = Array.from({ length: 11 }, () => call('Bash', { command: 'make' }, 'ok'));
  await configure(request, {
    jobs: { source: { state: 'running', conversation_state: 'running', current_attempt_id: 1 } },
    attempts: [attempt(calls)],
  });
  await page.goto('/source');
  await expect(stepRows(page).last()).toBeVisible();
  // What the mark says after each change to the page, a frame that is painted once included.
  await page.evaluate((mark) => {
    const said: string[] = [];
    Object.assign(window, { said });
    new MutationObserver(() => {
      const text = document.querySelector(mark)?.textContent;
      if (text && said.at(-1) !== text) said.push(text);
    }).observe(document.body, { subtree: true, childList: true, characterData: true });
  }, '[data-steer-badge]');
  await emitRecords(request, [tells(12, ownerMessage(LONG))]);
  await expect(page.locator('[data-steer-badge]')).toHaveText(CHAT_MARK);
  expect(await page.evaluate(() => (window as unknown as { said: string[] }).said)).toEqual([
    CHAT_MARK,
  ]);
});
