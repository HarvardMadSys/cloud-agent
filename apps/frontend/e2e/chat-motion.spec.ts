import { type APIRequestContext, type Page } from '@playwright/test';
import { settled } from './motion';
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
  const tops = await page.evaluate(() => (window as unknown as Noted).followed);
  const [first, last] = [tops[0], tops[tops.length - 1]];
  const [low, high] = [Math.min(first, last), Math.max(first, last)];
  return { first, last, between: tops.filter((top) => top > low + 1 && top < high - 1).length };
}

/**
 * Presses the process toggle twice, the second time partway through the slide the first began, and
 * tells for each press where the element with exactly `text` was drawn and where its slide starts.
 * Both are read by the animation's own clock: on a busy machine frames are dropped, and a slide
 * seen on few of them looks like a jump.
 */
async function pressTwice(page: Page, text: string) {
  return page.evaluate(async (words) => {
    const button = [...document.querySelectorAll('button')].find((one) =>
      /process/.test(one.textContent ?? ''),
    )!;
    const row = [...document.querySelectorAll('[data-block-key] *')].find(
      (one) =>
        !one.closest('[data-exit-ghost]') &&
        [...one.childNodes].some(
          (node) => node.nodeType === Node.TEXT_NODE && node.nodeValue?.trim() === words,
        ),
    )!;
    const top = () => row.getBoundingClientRect().top;
    const slides = () =>
      document.getAnimations().filter(({ effect }) => {
        if (!(effect instanceof KeyframeEffect) || !effect.target?.contains(row)) return false;
        return effect.getKeyframes().some((frame) => 'transform' in frame);
      });
    const press = async () => {
      const pressedAt = top();
      const before = new Set(slides());
      const deadline = performance.now() + 5_000;
      button.click();
      let begun: Animation[] = [];
      while (begun.length === 0) {
        if (performance.now() > deadline) throw new Error('The press started no slide.');
        await new Promise(requestAnimationFrame);
        begun = slides().filter((slide) => !before.has(slide));
      }
      for (const slide of begun) slide.currentTime = 0;
      return { pressedAt, startsAt: top(), begun };
    };
    const first = await press();
    for (const slide of first.begun) slide.currentTime = 90;
    const second = await press();
    return [first, second].map(({ pressedAt, startsAt }) => ({ pressedAt, startsAt }));
  }, text);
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
  await follow(page, 'Reasoning');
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

test('when a run ends its steps fade away and the answer slides into their place', async ({
  page,
  request,
}) => {
  await running(page, request, [...steps, event(7, 'message', { text: REPLY })]);
  await follow(page, REPLY);
  await finish(request);
  await expect(page.getByRole('button', { name: /^Show process/ }).first()).toBeVisible();
  const { first, last, between } = await path(page);
  expect(last).toBeLessThan(first - 10);
  expect(between).toBeGreaterThan(2);
  await expect(page.locator('[data-exit-ghost]')).toHaveCount(0);
});

test('a disclosure holds its toggle still, moves the rest, and turns round midway', async ({
  page,
  request,
}) => {
  await running(page, request, [...steps, event(7, 'message', { text: REPLY })]);
  await finish(request);
  const toggle = page.getByRole('button', { name: /^(Show|Hide) process/ }).first();
  await expect(toggle).toBeVisible();
  await settled(page.locator('body'));
  const held = (await toggle.boundingBox())!.y;
  await follow(page, REPLY);
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  const opened = await path(page);
  expect(opened.last).toBeGreaterThan(opened.first + 10);
  expect(opened.between).toBeGreaterThan(2);
  expect((await toggle.boundingBox())!.y).toBeCloseTo(held, 0);

  // Closed, and opened again before that has ended: each slide starts from where the reply was
  // drawn at the press, and it lands where it was.
  const [closing, reopening] = await pressTwice(page, REPLY);
  expect(closing.pressedAt).toBeCloseTo(opened.last, 0);
  expect(closing.startsAt).toBeCloseTo(closing.pressedAt, 0);
  expect(reopening.pressedAt).toBeGreaterThan(opened.first + 10);
  expect(reopening.pressedAt).toBeLessThan(opened.last - 10);
  expect(reopening.startsAt).toBeCloseTo(reopening.pressedAt, 0);
  expect((await path(page)).last).toBeCloseTo(opened.last, 0);
  expect((await toggle.boundingBox())!.y).toBeCloseTo(held, 0);
});

test('a sent message rises into the conversation once', async ({ page, request }) => {
  await page.goto('/source');
  const box = page.getByRole('textbox', { name: 'Add a follow-up' });
  await configure(request, { delayMessage: true });
  await settled(page.locator('body'));
  await box.fill('Add a test for the parser');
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
  await follow(page, REPLY);
  await finish(request);
  const toggle = page.getByRole('button', { name: /^Show process/ }).first();
  await expect(toggle).toBeVisible();
  await toggle.click();
  await expect(page.locator('[data-exit-ghost], [data-gliding]')).toHaveCount(0);
  expect((await path(page)).between).toBe(0);
});
