import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { STANDARD_ACTIVITY, box, configure, fromEnd, noUnknownCalls, outlineGone } from './fixture';
import { expect, test } from './network-change';

const T0 = Date.parse('2026-10-17T00:00:05.000Z');
const PARAGRAPH =
  'The writer quoted every field, which broke the importer that reads the logic and the display of each record.';

function event(
  id: number,
  job: string,
  turn: number,
  event_type: string,
  payload: Record<string, unknown>,
) {
  return {
    id,
    seq: id,
    attempt_id: turn,
    job_id: job,
    turn_no: turn,
    event_type,
    payload,
    created_at: new Date(T0 + id * 1000).toISOString(),
  };
}

function turn(job: string, turnNo: number, count: number, from: number) {
  const events = [];
  let id = from;
  for (let index = 0; index < count; index += 1) {
    const usage_id = `msg-${turnNo}-${index}`;
    const call = `call-${turnNo}-${index}`;
    const output = Array.from({ length: 12 }, (_, line) => `part${index + 1} line ${line + 1}`);
    events.push(
      event(id, job, turnNo, 'message', { text: `I will look at part ${index + 1}.`, usage_id }),
      event(id + 1, job, turnNo, 'tool_use', {
        id: call,
        name: 'commandExecution',
        input: `ls part${index + 1}`,
        usage_id,
      }),
      event(id + 2, job, turnNo, 'tool_result', { tool_use_id: call, content: output.join('\n') }),
    );
    id += 3;
  }
  const answer = Array.from({ length: 2 }, (_, index) => `Answer ${index + 1}: ${PARAGRAPH}`);
  events.push(event(id, job, turnNo, 'message', { text: answer.join('\n\n') }));
  return events;
}

async function oneTurn(page: Page, request: APIRequestContext) {
  await configure(request, { threadEvents: { source: turn('source', 1, 6, 1) } });
  return open(page, '/source');
}

async function twoTurns(page: Page, request: APIRequestContext) {
  const sent = await request.post('/api/v1/agent/threads/thread-source/messages', {
    data: { prompt: 'Now accept quoted numbers too.' },
    headers: { 'Idempotency-Key': 'second-turn' },
  });
  expect(sent.ok()).toBe(true);
  await configure(request, {
    jobs: { 'followup-1': { state: 'succeeded', conversation_state: 'idle' } },
    threadEvents: { 'followup-1': [...turn('source', 1, 3, 1), ...turn('followup-1', 2, 6, 100)] },
  });
  const opened = await open(page, '/followup-1');
  await expect(rail(page)).toBeVisible();
  return opened;
}

/** The Detailed transcript, the one view that lists a run's calls under its chips. */
async function detailed(page: Page) {
  await page.getByRole('button', { name: /^Activity/ }).click();
  await page.getByRole('menuitemradio', { name: /^Detailed/ }).click();
  await expect(page.getByRole('menu')).toHaveCount(0);
}

const rail = (page: Page) => page.getByRole('navigation', { name: 'Runs in this task' });
const back = (page: Page) => page.getByRole('button', { name: /^Back to bottom/ });

async function open(page: Page, path: string) {
  await page.goto(path);
  const transcript = page.getByRole('region', { name: 'Task progress', exact: true });
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  await expect(transcript.getByText(`Answer 2: ${PARAGRAPH}`).last()).toBeVisible();
  await outlineGone(page);
  await expect(back(page)).toBeHidden();
  return transcript;
}

/** Scrolls 200px up from the end with the wheel at `x`, and sees that the page leaves it there. */
async function wheelUp(page: Page, transcript: Locator, x: number) {
  await page.mouse.move(x, 300);
  await page.mouse.wheel(0, -200);
  await expect(back(page)).toBeVisible();
  await expect.poll(() => fromEnd(page)).toBeGreaterThan(150);
  // A page that puts the end back a moment later has shown the button by then.
  const nearest = await transcript.evaluate(async (region) => {
    const until = performance.now() + 500;
    let distance = Infinity;
    while (performance.now() < until) {
      await new Promise(requestAnimationFrame);
      distance = Math.min(distance, region.scrollHeight - region.clientHeight - region.scrollTop);
    }
    return distance;
  });
  expect(nearest).toBeGreaterThan(150);
}

/** The layout a click caused, and the scroll hook's answer to it. */
async function frames(page: Page) {
  await page.evaluate(
    () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
  );
}

async function columnEdges(transcript: Locator) {
  return transcript.evaluate((region) => {
    const column = region.firstElementChild as HTMLElement;
    const composer = region
      .querySelector('textarea[aria-label="Add a follow-up"]')!
      .closest('.sticky')!;
    return {
      text:
        column.getBoundingClientRect().right - parseFloat(getComputedStyle(column).paddingRight),
      column: column.getBoundingClientRect().right,
      right: region.getBoundingClientRect().left + region.clientWidth,
      composer: composer.getBoundingClientRect().top,
    };
  });
}

async function expectSolid(page: Page) {
  const paint = await back(page).evaluate((element) => {
    const style = getComputedStyle(element);
    return { background: style.backgroundColor, shadow: style.boxShadow };
  });
  expect(paint.background).toBe('rgb(255, 255, 255)');
  expect(paint.shadow).not.toBe('none');
}

async function expectInGutter(page: Page, transcript: Locator) {
  const button = await box(back(page));
  const edges = await columnEdges(transcript);
  expect(button.x).toBeGreaterThan(edges.text);
  expect(button.x + button.width).toBeLessThanOrEqual(edges.right);
  expect(edges.composer - (button.y + button.height)).toBeCloseTo(16, 0);
  await expectSolid(page);
  return button;
}

/**
 * With no room beside the text it sits at the right end of the composer's top edge, over the
 * transcript, whose text shows and takes the pointer beside it. The composer's top edge is its
 * status line, 28px on the box.
 */
async function expectOnComposer(page: Page, transcript: Locator) {
  const found = await back(page).evaluate((button) => {
    const band = button.parentElement!;
    const composer = band.parentElement!;
    const rect = (element: Element) => element.getBoundingClientRect();
    const [mine, strip, sticky] = [rect(button), rect(band), rect(composer)];
    const field = composer.querySelector('.ui-composer')!;
    const box = rect(field);
    const line = rect(field.previousElementSibling!);
    // What a press reaches beside the button, and on it.
    const beside = document.elementFromPoint(strip.left + 24, mine.top + mine.height / 2);
    const on = document.elementFromPoint(mine.left + mine.width / 2, mine.top + mine.height / 2);
    return {
      button: { top: mine.top, bottom: mine.bottom, right: mine.right },
      band: { top: strip.top, bottom: strip.bottom, left: strip.left, right: strip.right },
      sticky: { top: sticky.top, left: sticky.left, right: sticky.right },
      composer: { top: line.height > 0 ? line.top : box.top, right: box.right },
      line: { height: line.height, bottom: line.bottom, box: box.top },
      paint: getComputedStyle(band).backgroundColor,
      beside:
        beside !== null && !composer.contains(beside) && beside.closest('[role="region"]') !== null,
      on: on !== null && button.contains(on),
    };
  });
  expect(found.band.bottom).toBeCloseTo(found.sticky.top, 0);
  expect(found.band.left).toBeCloseTo(found.sticky.left, 0);
  expect(found.band.right).toBeCloseTo(found.sticky.right, 0);
  expect(found.paint).toBe('rgba(0, 0, 0, 0)');
  expect(found.button.top).toBeGreaterThanOrEqual(found.band.top);
  expect(found.button.bottom).toBeLessThanOrEqual(found.band.bottom + 0.5);
  expect(found.button.right).toBeCloseTo(found.composer.right, 0);
  expect(found.composer.top - found.button.bottom).toBeLessThanOrEqual(16);
  if (found.line.height > 0) {
    expect(found.line.height).toBeCloseTo(28, 0);
    expect(found.line.bottom).toBeCloseTo(found.line.box, 0);
  }
  expect(found.beside).toBe(true);
  expect(found.on).toBe(true);
  await expectSolid(page);
  const edges = await columnEdges(transcript);
  expect(edges.column - edges.text).toBeCloseTo(16, 0);
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript(([key, level]) => localStorage.setItem(key, level), STANDARD_ACTIVITY);
});
test.afterEach(noUnknownCalls);

test.describe('at 1084x685', () => {
  test.use({ viewport: { width: 1084, height: 685 } });

  // Standard and Compact leave a call to Step details; the Detailed transcript
  // lists a run's calls under its chips, open, with a toggle that folds them.
  test('a run’s calls folded and opened again leave their toggle where it was', async ({
    page,
    request,
  }) => {
    const transcript = await oneTurn(page, request);
    await detailed(page);
    const toggle = transcript.getByRole('button', { name: /^(Show|Hide) tool call$/ }).last();
    await toggle.scrollIntoViewIfNeeded();
    await frames(page);
    const before = await box(toggle);
    expect(before.y).toBeGreaterThan((await box(transcript)).y);

    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await frames(page);
    expect((await box(toggle)).y).toBeCloseTo(before.y, 0);

    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await frames(page);
    expect((await box(toggle)).y).toBeCloseTo(before.y, 0);
    await expect(transcript.getByText(/part6 line 12/).first()).toBeVisible();
  });

  test('a toggle above the reading line stays where it was while the reader holds a position', async ({
    page,
    request,
  }) => {
    const transcript = await oneTurn(page, request);
    await detailed(page);
    const toggle = transcript.getByRole('button', { name: /^(Show|Hide) tool call$/ }).nth(2);
    // The reading line is 80px below the view's top, and the row there is what a reflow keeps in
    // place.
    const top = (await box(transcript)).y;
    await toggle.scrollIntoViewIfNeeded();
    await page.mouse.move(600, 300);
    for (let step = 0; step < 40; step += 1) {
      const below = (await box(toggle)).y - top;
      if (below >= 4 && below < 24) break;
      await page.mouse.wheel(0, below < 4 ? Math.max(-100, below - 10) : Math.min(100, below - 10));
      await frames(page);
    }
    const before = await box(toggle);
    expect(before.y - top).toBeGreaterThanOrEqual(4);
    expect(before.y - top).toBeLessThan(24);

    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await frames(page);
    expect((await box(toggle)).y).toBeCloseTo(before.y, 0);
    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await frames(page);
    expect((await box(toggle)).y).toBeCloseTo(before.y, 0);
    await expect(transcript.getByText(/part3 line 12/).first()).toBeVisible();
  });

  test('without the rail, Back to bottom sits on the composer and hides no band of text', async ({
    page,
    request,
  }) => {
    const transcript = await oneTurn(page, request);
    await wheelUp(page, transcript, 600);
    await expectOnComposer(page, transcript);
    await back(page).click();
    await expect(back(page)).toBeHidden();
    await expect(transcript.getByText(`Answer 2: ${PARAGRAPH}`).last()).toBeVisible();
  });

  test('Back to bottom sits under the rail, which shares its gutter', async ({ page, request }) => {
    const transcript = await twoTurns(page, request);
    await wheelUp(page, transcript, 600);
    const button = await expectInGutter(page, transcript);
    const marks = await box(rail(page));
    expect(button.y).toBeGreaterThan(marks.y + marks.height);
    expect(Math.abs(button.x + button.width / 2 - (marks.x + marks.width / 2))).toBeLessThan(12);
  });

  test('the rail’s marks darken while it is hovered, and a preview closes within 100ms of leaving', async ({
    page,
    request,
  }) => {
    await page.clock.install();
    await twoTurns(page, request);
    const resting = page.getByRole('button', { name: 'Go to run 1' }).locator('span');
    const current = page.getByRole('button', { name: 'Go to run 2' });
    await expect(current).toHaveAttribute('aria-current', 'true');
    // zinc-300 at rest, zinc-500 while the pointer is on the rail.
    await expect(resting).toHaveCSS('background-color', 'rgb(212, 212, 216)');
    await current.hover();
    await expect(resting).toHaveCSS('background-color', 'rgb(113, 113, 122)');
    const preview = page.getByRole('tooltip');
    await expect(preview).toBeVisible();
    // A previewed mark is zinc-600; the current mark is zinc-900.
    await page.getByRole('button', { name: 'Go to run 1' }).hover();
    await expect(resting).toHaveCSS('background-color', 'rgb(82, 82, 91)');
    await expect(current.locator('span')).toHaveCSS('background-color', 'rgb(24, 24, 27)');

    await page.clock.pauseAt(await page.evaluate(() => Date.now() + 1000));
    await page.mouse.move(400, 300);
    await page.clock.runFor(100);
    await expect(preview).toBeHidden();
    await page.clock.resume();
    await expect(resting).toHaveCSS('background-color', 'rgb(212, 212, 216)');

    await current.focus();
    await expect(resting).toHaveCSS('background-color', 'rgb(113, 113, 122)');
  });
});

for (const width of [404, 320]) {
  test.describe(`at ${width}x685`, () => {
    test.use({ viewport: { width, height: 685 } });

    test('Back to bottom sits on the composer and hides no band of text', async ({
      page,
      request,
    }) => {
      const transcript = await oneTurn(page, request);
      await wheelUp(page, transcript, width / 2);
      await expectOnComposer(page, transcript);
    });
  });
}
