import type { APIRequestContext, Locator, Page } from '@playwright/test';
import { EVENTS } from './contextFixture';
import { box, configure, messageBox, noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

// A task's message box on a phone: one row, whose + opens a sheet with what a wider screen has in
// the box, and whose end is Stop, Send or nothing.

const PHONE = { width: 393, height: 720 };
const RUNNING = {
  state: 'running',
  conversation_state: 'running',
  current_attempt_id: 1,
  telemetry_attempt_id: 1,
  finished_at: null,
};
const WORKING = EVENTS.slice(0, 3);

test.use({ viewport: PHONE, isMobile: true, hasTouch: true });
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
});
test.afterEach(noUnknownCalls);

const field = (page: Page) => page.getByLabel('Add a follow-up', { exact: true });
const inBox = (page: Page, name: string) =>
  messageBox(page).getByRole('button', { name, exact: true });
const sheetOf = (page: Page, name: string | RegExp = 'Add to message') =>
  page.getByRole('dialog', { name, exact: true });
const finished = (request: APIRequestContext) =>
  configure(request, { threadEvents: { source: EVENTS } });
const running = (request: APIRequestContext) =>
  configure(request, { jobs: { source: RUNNING }, threadEvents: { source: WORKING } });

/** Where an element ends up once what brings it has ended. */
async function atRest(element: Locator) {
  await element.evaluate((node) =>
    Promise.all(node.getAnimations({ subtree: true }).map((animation) => animation.finished)),
  );
  return box(element);
}

test('the box is one row at rest, and Send comes with the first word', async ({
  page,
  request,
}) => {
  await finished(request);
  await page.goto('/source');
  const plus = await box(inBox(page, 'Add to message'));
  const text = await box(field(page));
  expect(plus.x + plus.width).toBeLessThanOrEqual(text.x);
  expect(plus.width).toBeGreaterThanOrEqual(44);
  expect(plus.height).toBeGreaterThanOrEqual(44);
  expect((await box(messageBox(page))).height).toBeLessThanOrEqual(56);
  await expect(inBox(page, 'Send')).toHaveCount(0);
  for (const name of ['Prompt options', 'Model for this run', 'Reasoning for this run'])
    await expect(inBox(page, name)).toBeHidden();

  await field(page).tap();
  await field(page).fill('Also add a test for a second discount.');
  const send = await atRest(inBox(page, 'Send'));
  expect(send).toMatchObject({ width: 44, height: 44 });
  await inBox(page, 'Send').tap();
  await expect(page.getByText('Also add a test for a second discount.')).toBeVisible();
  // The keyboard goes with the message.
  await expect(field(page)).not.toBeFocused();
});

test('Stop stands in the box while the agent runs, and a draft adds Queue beside it', async ({
  page,
  request,
}) => {
  await running(request);
  await page.goto('/source');
  const stop = page.getByRole('button', { name: /^Stop/ });
  await expect(stop).toHaveCount(1);
  await expect(messageBox(page).getByRole('button', { name: 'Stop', exact: true })).toBeVisible();
  expect(await box(stop)).toMatchObject({ width: 44, height: 44 });

  await field(page).fill('Also run the linter.');
  const [end, queue] = [await atRest(stop), await atRest(inBox(page, 'Queue'))];
  expect(end.x + end.width).toBeLessThanOrEqual(queue.x);
  expect(queue.x + queue.width).toBeLessThanOrEqual(PHONE.width);
  await expect(page.getByRole('button', { name: 'Steer', exact: true })).toHaveCount(0);
});

test('the + sheet holds every choice for the message, a page at a time', async ({
  page,
  request,
}) => {
  await finished(request);
  await page.goto('/source');
  await inBox(page, 'Add to message').tap();
  const sheet = sheetOf(page);
  await expect(sheet).toBeVisible();
  const first = await atRest(sheet);
  expect(first.y + first.height).toBe(PHONE.height);
  expect(first).toMatchObject({ x: 0, width: PHONE.width });
  for (const row of [
    /^Model/,
    'Photo or file',
    /^Skills/,
    /^MCP servers/,
    /^Goal/,
    /^Prompt options/,
  ]) {
    const control = sheet.getByRole('button', { name: row });
    await expect(control).toBeVisible();
    expect((await box(control)).height).toBeGreaterThanOrEqual(48);
  }

  await sheet.getByRole('button', { name: /^MCP servers/ }).tap();
  const servers = sheetOf(page, 'MCP servers');
  await expect(servers.getByRole('button', { name: 'Back' })).toBeFocused();
  // The sheet keeps its height, so nothing under the finger moves.
  expect((await atRest(servers)).y).toBeCloseTo(first.y, 0);
  await servers.getByRole('button', { name: 'Back' }).tap();
  await expect(sheet.getByRole('button', { name: /^MCP servers/ })).toBeFocused();

  await sheet.getByRole('button', { name: /^Prompt options/ }).tap();
  await expect(sheet).toBeHidden();
  await expect(page.getByRole('dialog', { name: 'Prompt options' })).toBeVisible();
});

test('a goal chosen in the sheet starts in the box, which takes the keyboard', async ({
  page,
  request,
}) => {
  await finished(request);
  await page.goto('/source');
  await inBox(page, 'Add to message').tap();
  await sheetOf(page).getByRole('button', { name: /^Goal/ }).tap();
  await expect(sheetOf(page)).toBeHidden();
  await expect(field(page)).toHaveValue('/goal ');
  await expect(field(page)).toBeFocused();
});

test('the /model command opens the sheet at the models', async ({ page, request }) => {
  await finished(request);
  await page.goto('/source');
  await field(page).tap();
  await field(page).fill('/model');
  await field(page).press('Enter');
  await expect(sheetOf(page, 'Model')).toBeVisible();
});

/** A run that waits for the owner's answer to one question. */
async function ask(page: Page, options: number) {
  await page.route('**/v1/agent/threads/*/questions', (route) =>
    route.fulfill({
      json: {
        job_id: 'source',
        attempt_id: 1,
        questions: [
          {
            request_id: 'request-1',
            questions: [
              {
                id: 'rounding',
                header: 'Rounding',
                question: 'Which rounding should the invoice use?',
                multiple: false,
                allow_custom: true,
                kind: null,
                options: Array.from({ length: options }, (_, index) => ({
                  label: `Way ${index + 1}`,
                  description: 'The total matches the bank statement.',
                })),
              },
            ],
          },
        ],
      },
    }),
  );
}

test('a question stands over the box, leaves the conversation in view, and folds', async ({
  page,
  request,
}) => {
  await running(request);
  await ask(page, 9);
  await page.goto('/source');
  const card = page.getByRole('region', { name: 'Which rounding should the invoice use?' });
  await expect(card).toBeVisible();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  const at = await atRest(card);
  expect(at.height).toBeLessThanOrEqual(PHONE.height / 2);
  expect(at.y + at.height).toBeLessThanOrEqual((await box(messageBox(page))).y);
  // Nothing in it took the focus, which would have opened the keyboard.
  expect(await card.evaluate((node) => node.contains(document.activeElement))).toBe(false);
  for (const name of ['Skip question', 'Send answer'])
    await expect(card.getByRole('button', { name })).toBeInViewport({ ratio: 1 });

  await card.getByText('Way 2').tap();
  const title = card.getByRole('button', { name: 'Which rounding should the invoice use?' });
  await title.tap();
  await expect(card.getByRole('button', { name: 'Send answer' })).toHaveCount(0);
  await title.tap();
  await expect(card.getByRole('radio', { name: 'Way 2' })).toBeChecked();
});

test('on its side a phone lets the whole question scroll, down to its buttons', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 852, height: 260 });
  await running(request);
  await ask(page, 3);
  await page.goto('/source');
  const card = page.getByRole('region', { name: 'Which rounding should the invoice use?' });
  // A question that is still coming in moves what is typed in it out of view.
  await atRest(card);
  await card.getByText('Other', { exact: true }).tap();
  const answer = card.getByRole('textbox');
  await answer.tap();
  await answer.fill('Half to even.');
  await expect(answer).toBeInViewport({ ratio: 0.5 });
  const send = card.getByRole('button', { name: 'Send answer' });
  await send.scrollIntoViewIfNeeded();
  await expect(send).toBeInViewport({ ratio: 1 });
});

test('the prompt options opened from the sheet take the focus, and give it back to +', async ({
  page,
  request,
}) => {
  await finished(request);
  await page.goto('/source');
  await inBox(page, 'Add to message').tap();
  await sheetOf(page).getByRole('button', { name: 'Prompt options' }).tap();
  const options = page.getByRole('dialog', { name: 'Prompt options' });
  await expect(options).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(options).toBeHidden();
  await expect(inBox(page, 'Add to message')).toBeFocused();
});

test.describe('on a tablet', () => {
  test.use({ viewport: { width: 1024, height: 768 } });

  test('Send leaves the text its focus and the box its ring', async ({ page, request }) => {
    await finished(request);
    await page.goto('/source');
    await field(page).tap();
    await field(page).fill('Also add a test for a second discount.');
    const ring = () =>
      field(page).evaluate((node) => getComputedStyle(node.closest('.ui-composer')!).boxShadow);
    await expect.poll(ring).toContain('0px 0px 0px 1px');
    // Not a tap: Safari leaves the focus in the text for one, and Chromium gives it to the button.
    await field(page).evaluate((node: HTMLTextAreaElement) => node.form?.requestSubmit());
    await expect(field(page)).toHaveValue('');
    await expect(field(page)).toBeFocused();
  });
});
