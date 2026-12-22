import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Where Chat's transcript puts the reader, and what floats over it, as a
// browser lays it out. A run's list of calls, opened at the end of a conversation,
// grew the page upward and carried itself out of view, so the click seemed to
// do nothing. Back to bottom sat over the transcript's text. The turn rail's
// marks were faint on hover, and a mark's preview stayed after the pointer left.
// Gray in the app is zinc: zinc-300 is rgb(212, 212, 216), zinc-500
// rgb(113, 113, 122), zinc-600 rgb(82, 82, 91) and zinc-900 rgb(24, 24, 27).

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

/** A turn that ran `count` commands with twelve lines of output each, then answered. */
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

async function configure(request: APIRequestContext, config: Record<string, unknown>) {
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
}

/** One turn of six commands, opened at `/source`. */
async function oneTurn(page: Page, request: APIRequestContext) {
  await configure(request, { threadEvents: { source: turn('source', 1, 6, 1) } });
  return open(page, '/source');
}

/** Two turns, so the rail shows, opened at the second. */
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

/** The transcript, once it has opened at its end. */
async function open(page: Page, path: string) {
  await page.goto(path);
  const transcript = page.getByRole('region', { name: 'Task progress', exact: true });
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  await expect(transcript.getByText(`Answer 2: ${PARAGRAPH}`).last()).toBeVisible();
  await expect(back(page)).toBeHidden();
  return transcript;
}

async function box(locator: Locator) {
  const found = await locator.boundingBox();
  if (!found) throw new Error(`Not laid out: ${locator}`);
  return found;
}

/** Two frames, so the layout a click caused and the scroll hook's answer to it are done. */
async function frames(page: Page) {
  await page.evaluate(
    () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
  );
}

/** The right edges of the column, its text and Chat, and the top of the sticky composer. */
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

/** Back to bottom is solid, with a shadow. */
async function expectSolid(page: Page) {
  const paint = await back(page).evaluate((element) => {
    const style = getComputedStyle(element);
    return { background: style.backgroundColor, shadow: style.boxShadow };
  });
  expect(paint.background).toBe('rgb(255, 255, 255)');
  expect(paint.shadow).not.toBe('none');
}

/** With the rail, Back to bottom is in its gutter beside the text, 16px above the composer. */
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
 * Without the rail, Back to bottom is at the right end of the composer's top
 * edge, in a band of the page's surface as wide as the composer's own, so the
 * text scrolls under the band and is never under the button. The composer's
 * top edge is its status line, 28px on the box, where the line shows. The
 * column keeps its usual 1rem on each side.
 */
async function expectOnComposer(page: Page, transcript: Locator) {
  const found = await back(page).evaluate((button) => {
    const band = button.parentElement!;
    const composer = band.parentElement!;
    const rect = (element: Element) => element.getBoundingClientRect();
    const [mine, strip, sticky] = [rect(button), rect(band), rect(composer)];
    const field = composer.querySelector('.ui-composer')!;
    const box = rect(field);
    // On a phone, a task without to-dos has no status line.
    const line = rect(field.previousElementSibling!);
    // What the reader sees in the band beside the button, and on the button.
    const beside = document.elementFromPoint(strip.left + 24, mine.top + mine.height / 2);
    const on = document.elementFromPoint(mine.left + mine.width / 2, mine.top + mine.height / 2);
    return {
      button: { top: mine.top, bottom: mine.bottom, right: mine.right },
      band: { top: strip.top, bottom: strip.bottom, left: strip.left, right: strip.right },
      sticky: { top: sticky.top, left: sticky.left, right: sticky.right },
      composer: { top: line.height > 0 ? line.top : box.top, right: box.right },
      line: { height: line.height, bottom: line.bottom, box: box.top },
      paint: [getComputedStyle(band).backgroundColor, getComputedStyle(composer).backgroundColor],
      beside: beside === band,
      on: on !== null && button.contains(on),
    };
  });
  expect(found.band.bottom).toBeCloseTo(found.sticky.top, 0);
  expect(found.band.left).toBeCloseTo(found.sticky.left, 0);
  expect(found.band.right).toBeCloseTo(found.sticky.right, 0);
  expect(found.paint[0]).toBe(found.paint[1]);
  expect(found.paint[0]).not.toBe('rgba(0, 0, 0, 0)');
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
  // No gutter: the text runs to 1rem from the column's right edge.
  const edges = await columnEdges(transcript);
  expect(edges.column - edges.text).toBeCloseTo(16, 0);
}

// These rows are Standard's: Compact, the level of an account that has chosen
// none, folds a finished run's process rows. The browser holds Standard as the
// account's choice, under the key of `transcriptPresentationDefaultKey` for the
// fixture's user (`/v1/session/me` in service.mjs).
const STANDARD_ACTIVITY = ['agents.transcript.presentation.default:browser-owner', 'standard'];

test.beforeEach(async ({ request, page }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await page.addInitScript(([key, level]) => localStorage.setItem(key, level), STANDARD_ACTIVITY);
});
test.afterEach(async ({ request }) => {
  expect((await (await request.get('/__fixture/state')).json()).unknown).toEqual([]);
});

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

    // Opened again, what it lists is below it, and it has not moved.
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
    // Wheel until the toggle is just inside the view's top. The reading line
    // is 80px further down, and the row there, below the toggle, is what a
    // reflow keeps in place.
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

  test('without the rail, Back to bottom sits on the composer, over no text', async ({
    page,
    request,
  }) => {
    const transcript = await oneTurn(page, request);
    await page.mouse.move(600, 300);
    await page.mouse.wheel(0, -200);
    await expect(back(page)).toBeVisible();
    await expectOnComposer(page, transcript);
    // Back at the end, the band goes with the button.
    await back(page).click();
    await expect(back(page)).toBeHidden();
    await expect(transcript.getByText(`Answer 2: ${PARAGRAPH}`).last()).toBeVisible();
  });

  test('Back to bottom sits under the rail, which shares its gutter', async ({ page, request }) => {
    const transcript = await twoTurns(page, request);
    await page.mouse.move(600, 300);
    await page.mouse.wheel(0, -200);
    await expect(back(page)).toBeVisible();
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
    // A previewed mark is zinc-600, three steps from the current mark's zinc-900.
    await page.getByRole('button', { name: 'Go to run 1' }).hover();
    await expect(resting).toHaveCSS('background-color', 'rgb(82, 82, 91)');
    await expect(current.locator('span')).toHaveCSS('background-color', 'rgb(24, 24, 27)');

    // Time stands still but for the 100ms the test lets pass.
    await page.clock.pauseAt(await page.evaluate(() => Date.now() + 1000));
    await page.mouse.move(400, 300);
    await page.clock.runFor(100);
    await expect(preview).toBeHidden();
    await page.clock.resume();
    await expect(resting).toHaveCSS('background-color', 'rgb(212, 212, 216)');

    // Focus on the rail raises the marks as the pointer does.
    await current.focus();
    await expect(resting).toHaveCSS('background-color', 'rgb(113, 113, 122)');
  });
});

for (const width of [404, 320]) {
  test.describe(`at ${width}x685`, () => {
    test.use({ viewport: { width, height: 685 } });

    test('Back to bottom sits on the composer, over no text', async ({ page, request }) => {
      const transcript = await oneTurn(page, request);
      await page.mouse.move(width / 2, 300);
      await page.mouse.wheel(0, -200);
      await expect(back(page)).toBeVisible();
      await expectOnComposer(page, transcript);
    });
  });
}
