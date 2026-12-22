import { type APIRequestContext, type Page } from '@playwright/test';
import {
  configure,
  emit,
  emitEvents,
  event,
  fromEnd,
  noUnknownCalls,
  outlineGone,
  view,
} from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

// A reply is drawn while it is written. The transcript follows its end: what is below the reply
// stands still, whatever makes the page taller, and a reader who has scrolled up keeps their line.

const SENTENCE =
  'The writer quoted every field, which broke the importer that reads the logic of each record. ';
const FIRST = `First, a look at the parser. ${SENTENCE}`;
const PIECES = [
  `\n\n## What changed\n\n${SENTENCE}${SENTENCE}`,
  `${SENTENCE}\n\n- the **older** form\n- the newer form\n`,
  '\n```ts\nexport function parse(text: string) {\n  return text.split(",");\n}\n```\n',
  '\n| Form | Reads |\n| --- | --- |\n| old | yes |\n| new | yes |\n',
  `\n${SENTENCE}${SENTENCE}That is all of it.`,
];

let next = 100;

const piece = (delta: string) =>
  event((next += 1), 'raw', { protocol: 'reply-preview', preview_id: 'reply', delta });

/** The line under the reply that says what the agent is doing. */
const status = '[data-turn-key] [role="status"]';
const reply = (page: Page) => view(page).locator('[data-markdown]').last();

/** A running turn longer than the window, whose reply has begun. */
async function writing(page: Page, request: APIRequestContext) {
  await configure(request, {
    jobs: { source: { state: 'running', conversation_state: 'running', current_attempt_id: 1 } },
    threadEvents: {
      source: [
        event(1, 'lifecycle', { phase: 'started' }, 60),
        event(2, 'lifecycle', { phase: 'workspace_ready' }, 58),
        event(3, 'lifecycle', { phase: 'turn_started' }, 57),
        ...Array.from({ length: 6 }, (_, index) =>
          event(4 + index, 'message', { text: `Note ${index}. ${SENTENCE.repeat(4)}` }, 40 - index),
        ),
      ],
    },
  });
  await page.goto('/source');
  await expect(page.getByRole('status', { name: 'Agent status' })).toBeVisible();
  await emitEvents(request, [piece(FIRST)]);
  await expect(reply(page)).toContainText('First, a look at the parser.');
  await outlineGone(page);
}

test.use({ viewport: { width: 1084, height: 685 } });
test.afterEach(noUnknownCalls);

test('nothing under a reply moves while it is written, on any frame', async ({ page, request }) => {
  await writing(page, request);
  await settled(page.locator('body'));
  await page.evaluate((line) => {
    const seen = { bottoms: [] as number[], fromEnd: [] as number[], shift: 0 };
    Object.assign(window, { seen });
    const scroller = document.querySelector('[data-conversation]')!;
    // Before the frame is laid out: a correction still to come shows here, and the browser
    // counts one as a layout shift.
    const look = () => {
      seen.bottoms.push(document.querySelector(line)!.getBoundingClientRect().bottom);
      seen.fromEnd.push(scroller.scrollHeight - scroller.clientHeight - scroller.scrollTop);
      requestAnimationFrame(look);
    };
    requestAnimationFrame(look);
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        seen.shift += (entry as PerformanceEntry & { value: number }).value;
      }
    }).observe({ type: 'layout-shift' });
  }, status);

  const height = await view(page).evaluate((node) => node.scrollHeight);
  for (const delta of PIECES) {
    await emit(request, { job: 'source', events: [piece(delta)] });
    await page.waitForTimeout(200);
  }
  await expect(reply(page)).toContainText('That is all of it.');
  await settled(page.locator('body'));
  expect(await view(page).evaluate((node) => node.scrollHeight)).toBeGreaterThan(height + 300);

  const seen = await page.evaluate(
    () =>
      (window as unknown as { seen: { bottoms: number[]; fromEnd: number[]; shift: number } }).seen,
  );
  expect(Math.max(...seen.bottoms) - Math.min(...seen.bottoms)).toBeLessThanOrEqual(1);
  expect(Math.max(...seen.fromEnd)).toBeLessThanOrEqual(2);
  expect(seen.shift).toBeLessThan(0.01);
});

test('growth that adds nothing to the page, as from a late font, is followed in its own frame', async ({
  page,
  request,
}) => {
  await writing(page, request);
  await settled(page.locator('body'));
  const painted = await reply(page).evaluate(async (element) => {
    const scroller = element.closest('[data-conversation]')!;
    const before = scroller.scrollHeight;
    await new Promise(requestAnimationFrame);
    (element as HTMLElement).style.paddingTop = '60px';
    // The message is handled after the frame that this callback is part of.
    const { port1, port2 } = new MessageChannel();
    await new Promise((resolve) => {
      port1.onmessage = resolve;
      port2.postMessage(null);
    });
    const { scrollHeight, clientHeight, scrollTop } = scroller;
    return { grew: scrollHeight - before, fromEnd: scrollHeight - clientHeight - scrollTop };
  });
  expect(painted.grew).toBeGreaterThan(20);
  expect(painted.fromEnd).toBeLessThanOrEqual(2);
});

test('a reader who has scrolled up keeps their line, and Back to bottom follows again', async ({
  page,
  request,
}) => {
  await writing(page, request);
  await settled(page.locator('body'));
  await page.mouse.move(500, 300);
  await page.mouse.wheel(0, -250);
  const back = page.getByRole('button', { name: /^Back to bottom/ });
  await expect(back).toBeVisible();
  const note = view(page).getByText(/^Note 4\./);
  const top = (await note.boundingBox())!.y;

  for (const delta of PIECES) {
    await emit(request, { job: 'source', events: [piece(delta)] });
  }
  await expect(reply(page)).toContainText('That is all of it.');
  expect((await note.boundingBox())!.y).toBeCloseTo(top, 0);
  expect(await fromEnd(page)).toBeGreaterThan(250);

  await back.click();
  await emit(request, { job: 'source', events: [piece(` ${SENTENCE.repeat(3)}And the end.`)] });
  await expect(reply(page)).toContainText('And the end.');
  expect(await fromEnd(page)).toBeLessThanOrEqual(2);
});

/** What the reply reads, each time it changes, as the page's clock moves on by `ms`. */
async function readings(page: Page, ms: number) {
  const read: string[] = [(await reply(page).textContent()) ?? ''];
  for (let at = 0; at < ms; at += 20) {
    await page.clock.runFor(20);
    // React's own work is queued as messages, which the clock does not hold.
    const text = await reply(page).evaluate(async (element) => {
      const { port1, port2 } = new MessageChannel();
      await new Promise((resolve) => {
        port1.onmessage = resolve;
        port2.postMessage(null);
      });
      return element.textContent ?? '';
    });
    if (text !== read[read.length - 1]) read.push(text);
  }
  return read.slice(1);
}

async function stopClock(page: Page) {
  await settled(page.locator('body'));
  await page.clock.pauseAt(await page.evaluate(() => Date.now() + 1000));
}

test('a piece is drawn a few words at a time, and the complete reply at once', async ({
  page,
  request,
}) => {
  await page.clock.install();
  await writing(page, request);
  await stopClock(page);

  const more = SENTENCE.repeat(3);
  await emit(request, { job: 'source', events: [piece(more)] });
  const drawn = await readings(page, 1000);
  const whole = (FIRST + more).trimEnd();
  expect(drawn.at(-1)).toBe(whole);
  expect(drawn.length).toBeGreaterThan(2);
  for (const text of drawn) expect(whole.startsWith(text)).toBe(true);

  await emit(request, {
    job: 'source',
    events: [event((next += 1), 'message', { text: FIRST + more + more, preview_id: 'reply' })],
  });
  expect(await readings(page, 600)).toEqual([(FIRST + more + more).trimEnd()]);
});

test('with reduced motion each piece is drawn at once', async ({ page, request }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.clock.install();
  await writing(page, request);
  await stopClock(page);
  await emit(request, { job: 'source', events: [piece(SENTENCE.repeat(3))] });
  expect(await readings(page, 600)).toEqual([(FIRST + SENTENCE.repeat(3)).trimEnd()]);
});
