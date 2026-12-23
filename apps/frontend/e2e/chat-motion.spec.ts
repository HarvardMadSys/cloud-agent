import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { chooseLevel, stepRow, workLines, type Level } from './chatLevels';
import { playbackRate, pressTwice, settled } from './motion';
import { expect, test } from './network-change';

// How the chat moves (`lib/glide.ts`): what a run adds or folds away, a
// disclosure and a sent message displace the rows around them, which slide to
// where they now are and leave nothing on themselves at rest. Positions are
// read on every frame, so a row that jumps and one that slides can be told
// apart.

function event(id: number, event_type: string, payload: Record<string, unknown>) {
  const created_at = new Date(Date.now() - (100 - id) * 1000).toISOString();
  return {
    id,
    attempt_id: 1,
    seq: id,
    event_type,
    payload,
    created_at,
    job_id: 'source',
    turn_no: 1,
  };
}

/** What the page notes about its own frames, for the test to read back. */
interface Noted {
  followed: number[];
  statusTops: number[];
}

const REPLY = 'The parser now reads both forms.';
const steps = [
  event(1, 'lifecycle', { phase: 'started' }),
  event(2, 'lifecycle', { phase: 'workspace_ready' }),
  event(3, 'lifecycle', { phase: 'turn_started' }),
  event(4, 'thinking', { text: 'The two forms differ in their separator.\n\nBoth are lists.' }),
  event(5, 'tool_use', { id: 'a', name: 'Read', input: { file_path: 'src/parser.ts' } }),
  event(6, 'tool_result', { tool_use_id: 'a', content: 'export {}', is_error: false }),
];

async function configure(request: APIRequestContext, data: Record<string, unknown>) {
  expect((await request.post('/__fixture/config', { data })).ok()).toBe(true);
}

async function emit(request: APIRequestContext, events: unknown[]) {
  const response = await request.post('/__fixture/emit', { data: { job: 'source', events } });
  expect(response.ok()).toBe(true);
  return response.json();
}

async function running(page: Page, request: APIRequestContext, events: unknown[] = steps) {
  await configure(request, {
    jobs: { source: { state: 'running', conversation_state: 'running', current_attempt_id: 1 } },
    threadEvents: { source: events },
  });
  await page.goto('/source');
  await expect(page.getByRole('status', { name: 'Agent status' })).toBeVisible();
  await expect.poll(async () => (await emit(request, [])).streams).toBeGreaterThan(0);
  await settled(page.locator('body'));
}

async function finish(request: APIRequestContext) {
  await configure(request, {
    jobs: {
      source: {
        state: 'succeeded',
        conversation_state: 'idle',
        finished_at: new Date().toISOString(),
      },
    },
  });
  await emit(request, [
    { id: 90, event_type: 'job_finished', state: 'succeeded', published_pr_url: null },
  ]);
}

/**
 * Notes where the element with exactly `text` is drawn on every frame, copies
 * left out. It looks once the frame has been painted: before that, a page just
 * changed has its new layout but not yet the glide to it.
 */
async function follow(page: Page, text: string) {
  await page.evaluate((words) => {
    const tops: number[] = [];
    Object.assign(window, { followed: tops });
    const painted = new MessageChannel();
    const next = () => requestAnimationFrame(() => painted.port2.postMessage(null));
    const look = () => {
      const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const parent = node.parentElement;
        if (node.nodeValue?.trim() !== words || !parent || parent.closest('[data-exit-ghost]'))
          continue;
        if (!parent.checkVisibility()) continue;
        tops.push(parent.getBoundingClientRect().top);
        break;
      }
      next();
    };
    painted.port1.onmessage = look;
    next();
  }, text);
}

/** The positions noted, and how many are strictly between the first and the last. */
async function path(page: Page) {
  await settled(page.locator('body'));
  // A busy machine may not have noted yet where the element came to rest.
  const tops = await page.evaluate(async () => {
    const noted = (window as unknown as Noted).followed;
    const atRest = noted.length + 2;
    while (noted.length < atRest) await new Promise((next) => requestAnimationFrame(next));
    return noted;
  });
  const [first, last] = [tops[0], tops[tops.length - 1]];
  const [low, high] = [Math.min(first, last), Math.max(first, last)];
  return { first, last, between: tops.filter((top) => top > low + 1 && top < high - 1).length };
}

test.beforeEach(async ({ request, page }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
});

test('a reply arriving in a run slides the status under it, and leaves nothing behind', async ({
  page,
  request,
}) => {
  await running(page, request);
  const status = page.getByRole('status', { name: 'Agent status' });
  const before = (await status.boundingBox())!.y;
  await page.evaluate(() => {
    const seen: number[] = [];
    Object.assign(window, { statusTops: seen });
    const look = () => {
      const row = document.querySelector('[data-turn-key] [role="status"]');
      if (row) seen.push(row.getBoundingClientRect().top);
      requestAnimationFrame(look);
    };
    requestAnimationFrame(look);
  });
  // Slow enough that a busy machine draws the slide too.
  await playbackRate(page, 0.1);
  await emit(request, [event(7, 'message', { text: REPLY })]);
  await expect(page.getByText(REPLY, { exact: true })).toBeVisible();
  await settled(page.locator('body'));
  const after = (await status.boundingBox())!.y;
  expect(after).toBeGreaterThan(before + 10);
  const seen = await page.evaluate(() => (window as unknown as Noted).statusTops);
  expect(seen.filter((top) => top > before + 1 && top < after - 1).length).toBeGreaterThan(2);
  await expect(page.locator('[data-gliding], [data-exit-ghost]')).toHaveCount(0);
  await expect(page.locator('[data-block-key]').last()).toHaveCSS('transform', 'none');
});

/** What the agent said, not the copy of a row that fades out. */
const reply = (page: Page) => page.locator('[data-block-key]').getByText(REPLY, { exact: true });

for (const level of ['Compact', 'Standard'] as Level[]) {
  test(`when a run ends its steps and its answer stay where they are, in ${level}`, async ({
    page,
    request,
  }) => {
    await running(page, request, [...steps, event(7, 'message', { text: REPLY })]);
    await chooseLevel(page, level);
    const work = level === 'Compact' ? workLines(page) : stepRow(page, 'Read parser.ts');
    await settled(page.locator('body'));
    const before = (await work.boundingBox())!.y;
    await follow(page, REPLY);
    await finish(request);
    await expect(page.getByRole('status', { name: 'Agent status' })).toHaveCount(0);
    await expect(reply(page)).toBeVisible();
    // An answer has 4px more above it than a message between two steps, and nothing else moves it.
    const { first, last } = await path(page);
    expect(Math.abs(last - first)).toBeLessThanOrEqual(4.5);
    expect((await work.boundingBox())!.y).toBeCloseTo(before, 0);
    if (level === 'Compact') await expect(work).toHaveText('1 step');
    await expect(page.locator('[data-exit-ghost]')).toHaveCount(0);
  });
}

test('a lower level chosen while a run goes on fades its steps away, and the reply slides into their place', async ({
  page,
  request,
}) => {
  await running(page, request, [...steps, event(7, 'message', { text: REPLY })]);
  await chooseLevel(page, 'Detailed');
  await settled(page.locator('body'));
  await follow(page, REPLY);
  // Slow enough that a busy machine draws the slide too.
  await playbackRate(page, 0.1);
  await chooseLevel(page, 'Compact');
  await expect(workLines(page)).toHaveText(['1 step']);
  const { first, last, between } = await path(page);
  expect(last).toBeLessThan(first - 10);
  expect(between).toBeGreaterThan(2);
  await expect(page.locator('[data-exit-ghost], [data-gliding]')).toHaveCount(0);
});

test('a disclosure holds its toggle still, moves the rest, and turns round midway', async ({
  page,
  request,
}) => {
  await running(page, request, [...steps, event(7, 'message', { text: REPLY })]);
  await finish(request);
  await chooseLevel(page, 'Compact');
  const toggle = workLines(page);
  await expect(toggle).toBeVisible();
  await settled(page.locator('body'));
  const held = (await toggle.boundingBox())!.y;
  await follow(page, REPLY);
  // Slow enough that a busy machine draws the slide too.
  await playbackRate(page, 0.1);
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  const opened = await path(page);
  expect(opened.last).toBeGreaterThan(opened.first + 10);
  expect(opened.between).toBeGreaterThan(2);
  expect((await toggle.boundingBox())!.y).toBeCloseTo(held, 0);

  // Closed, and opened again before that has ended: each slide starts from where the reply was
  // drawn at the press, and it lands where it was.
  const [closing, reopening] = await pressTwice(toggle, reply(page));
  expect(closing.pressedAt).toBeCloseTo(opened.last, 0);
  expect(closing.startsAt).toBeCloseTo(closing.pressedAt, 0);
  expect(reopening.pressedAt).toBeGreaterThan(opened.first + 10);
  expect(reopening.pressedAt).toBeLessThan(opened.last - 10);
  expect(reopening.startsAt).toBeCloseTo(reopening.pressedAt, 0);
  expect((await path(page)).last).toBeCloseTo(opened.last, 0);
  expect((await toggle.boundingBox())!.y).toBeCloseTo(held, 0);
});

/** The middle of `row`, and whether a press there would land on it. */
async function middleOf(row: Locator) {
  const { x, y, width, height } = (await row.boundingBox())!;
  const at = { x: x + width / 2, y: y + height / 2 };
  const onTop = () =>
    row.evaluate((button, { x, y }) => button.contains(document.elementFromPoint(x, y)), at);
  return { ...at, onTop };
}

test('a step takes a press while the reply still slides over it', async ({ page, request }) => {
  const long = Array.from({ length: 12 }, (_, index) => `Point ${index + 1}. ${REPLY}`);
  await running(page, request, [...steps, event(7, 'message', { text: long.join('\n\n') })]);
  await finish(request);
  await chooseLevel(page, 'Compact');
  const line = workLines(page);
  const row = stepRow(page, 'Read parser.ts');
  await line.click();
  await settled(page.locator('body'));
  const { x, y, onTop } = await middleOf(row);

  // Once with the whole press under the reply, once with the reply gone by the release.
  for (const held of [false, true]) {
    await line.click();
    await expect(row).toHaveCount(0);
    await settled(page.locator('body'));
    await playbackRate(page, 0.01);
    await line.click();
    await expect(row).toHaveAttribute('aria-expanded', 'false');
    await expect.poll(onTop).toBe(false);
    await page.mouse.move(x, y);
    await page.mouse.down();
    if (held) {
      await playbackRate(page, 1);
      await expect.poll(onTop).toBe(true);
    }
    await page.mouse.up();
    await expect(row).toHaveAttribute('aria-expanded', 'true');
    await playbackRate(page, 1);
    await settled(page.locator('body'));
    await row.click();
    await expect(row).toHaveAttribute('aria-expanded', 'false');
    await settled(page.locator('body'));
  }
});

test('a step opens although the run moved it before the release', async ({ page, request }) => {
  const notes = Array.from({ length: 30 }, (_, index) => `Note ${index + 1}. ${REPLY}`);
  await running(page, request, [
    ...steps.slice(0, 3),
    event(4, 'message', { text: notes.join('\n\n') }),
    ...steps.slice(4),
  ]);
  const row = stepRow(page, 'Read parser.ts');
  const { x, y, onTop } = await middleOf(row);
  expect(await onTop()).toBe(true);
  await page.mouse.move(x, y);
  await page.mouse.down();
  await emit(request, [event(20, 'message', { text: notes.slice(0, 3).join('\n\n') })]);
  await expect.poll(onTop).toBe(false);
  await page.mouse.up();
  await expect(row).toHaveAttribute('aria-expanded', 'true');
});

test('a sent message rises into the conversation once', async ({ page, request }) => {
  await page.goto('/source');
  const box = page.getByRole('textbox', { name: 'Add a follow-up' });
  await configure(request, { delayMessage: true });
  await settled(page.locator('body'));
  await box.fill('Add a test for the parser');
  await settled(page.locator('body'));
  // Slow enough that a busy machine still finds the bubble on its way.
  await playbackRate(page, 0.1);
  await box.press('Enter');
  const bubble = page.locator('[data-outgoing-message]');
  await expect(bubble).toBeVisible();
  expect(await bubble.evaluate((element) => element.getAnimations().length)).toBeGreaterThan(0);
  await settled(page.locator('body'));
  await expect(bubble).toHaveCSS('transform', 'none');
});

test('with reduced motion nothing slides and no copy is drawn', async ({ page, request }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await running(page, request, [...steps, event(7, 'message', { text: REPLY })]);
  await chooseLevel(page, 'Compact');
  await follow(page, REPLY);
  await finish(request);
  await expect(page.getByRole('status', { name: 'Agent status' })).toHaveCount(0);
  await expect(page.locator('[data-exit-ghost], [data-gliding]')).toHaveCount(0);
  expect((await path(page)).between).toBe(0);
  await follow(page, REPLY);
  await workLines(page).click();
  await expect(stepRow(page, 'Read parser.ts')).toBeVisible();
  await expect(page.locator('[data-exit-ghost], [data-gliding]')).toHaveCount(0);
  expect((await path(page)).between).toBe(0);
});
