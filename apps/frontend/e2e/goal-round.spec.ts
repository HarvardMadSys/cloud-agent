// Turns under a `/goal` (#1913): a reply is drawn without the report at its end, on every frame
// while it is written and after a reload. A turn the platform started opens with a note.
import { type APIRequestContext, type Page } from '@playwright/test';
import {
  box,
  configure,
  emit,
  emitEvents,
  event,
  noUnknownCalls,
  openTrajectory,
  outlineGone,
  view,
} from './fixture';
import { expect, test } from './network-change';

const PROMPT = [
  '<goal_round kind="work" round="1">',
  'This turn was started by the platform because the conversation has an active goal.',
  'Objective: "hello.txt says hello"',
  '</goal_round>',
].join('\n');
const REPLY = 'I made the file and read it back.';
const EVIDENCE = 'cat hello.txt: hello';
const REASON = 'Created hello.txt, then read it back to verify that it says hello and no more.';
const REPORT = [
  '```cloud-agent-goal-report',
  JSON.stringify({ version: 1, outcome: 'complete', reason: REASON, evidence: [EVIDENCE] }),
  '```',
].join('\n');
const TEXT = `${REPLY}\n\n${REPORT}`;
/** What of the protocol must never be drawn in Chat. */
const PROTOCOL = /goal_round|started by the platform|cloud-agent-goal|"version"|"outcome"|```/;

const ROUND = {
  task_prompt: PROMPT,
  turn_source: 'goal',
  goal_round: 1,
  current_attempt_id: 1,
};
const piece = (id: number, delta: string) =>
  event(id, 'raw', { protocol: 'reply-preview', preview_id: 'reply', delta });

/** Keeps what the page draws of the conversation on every frame, from each load of it on. */
async function watchFrames(page: Page) {
  await page.addInitScript(() => {
    const drawn = new Set<string>();
    Object.assign(window, { drawn });
    const look = () => {
      const chat = document.querySelector<HTMLElement>('[data-conversation]');
      if (chat) drawn.add(chat.innerText);
      requestAnimationFrame(look);
    };
    requestAnimationFrame(look);
  });
  return async () => {
    const seen = await page.evaluate(() => [
      ...(window as unknown as { drawn: Set<string> }).drawn,
    ]);
    expect(seen.some((text) => text.includes(REPLY))).toBe(true);
    expect(seen.filter((text) => PROTOCOL.test(text))).toEqual([]);
  };
}

/** Sends the reply in pieces that end inside the fence, inside its name and inside the JSON. */
async function write(page: Page, request: APIRequestContext) {
  const ends = [REPLY.length, 2, 5, 14, 40, 70, REPORT.length + 2].map((at, index) =>
    index ? REPLY.length + at : at,
  );
  for (const [index, end] of ends.entries()) {
    const from = index ? ends[index - 1] : 0;
    await emitEvents(request, [piece(10 + index, TEXT.slice(from, end))]);
    await page.waitForTimeout(150);
  }
  await expect(view(page).getByText(REPLY)).toBeVisible();
}

async function finish(request: APIRequestContext, fields: Record<string, unknown>) {
  await configure(request, {
    jobs: {
      source: {
        ...fields,
        state: 'succeeded',
        conversation_state: 'idle',
        finished_at: new Date().toISOString(),
      },
    },
  });
  await emitEvents(request, [event(40, 'message', { text: TEXT, preview_id: 'reply' })]);
  await emit(request, {
    job: 'source',
    events: [{ id: 90, event_type: 'job_finished', state: 'succeeded', published_pr_url: null }],
  });
}

test.afterEach(noUnknownCalls);

test('a goal round opens with a note, and its reply never shows the report', async ({
  page,
  request,
}) => {
  await configure(request, {
    jobs: { source: { ...ROUND, state: 'running', conversation_state: 'running' } },
    threadEvents: {
      source: [
        event(1, 'lifecycle', { phase: 'started' }, 9),
        event(2, 'lifecycle', { phase: 'turn_started' }, 8),
      ],
    },
  });
  const expectNoProtocol = await watchFrames(page);
  await page.goto('/source');
  const note = view(page).getByText('Goal round 1 · automatic');
  await expect(note).toBeVisible();
  await outlineGone(page);
  await write(page, request);
  await finish(request, {
    ...ROUND,
    goal_report_parse: 'valid',
    goal_report_outcome: 'complete',
    goal_report_detail: REASON,
  });
  await expect(view(page).getByRole('button', { name: 'Copy message' })).toHaveCount(1);
  await expectNoProtocol();

  await page.reload();
  await expect(note).toBeVisible();
  await expect(view(page).getByText(REPLY)).toBeVisible();
  await expectNoProtocol();
  await expect(view(page).getByRole('button', { name: 'Edit & rewind' })).toHaveCount(0);

  // On a phone the note keeps its name, and the reason goes under it.
  await page.setViewportSize({ width: 390, height: 800 });
  await expect(note).toBeVisible();
  const frame = await box(view(page).locator('details').filter({ hasText: 'Goal round 1' }));
  const reason = await box(view(page).getByTitle(REASON));
  expect(reason.x + reason.width).toBeLessThanOrEqual(frame.x + frame.width);
  await page.setViewportSize({ width: 1084, height: 800 });

  // What the reply is shown without is in the note, and the turn's record keeps all of it.
  await note.click();
  await expect(view(page).getByText(EVIDENCE)).toBeVisible();
  await expect(view(page).getByText(/started by the platform/)).toBeVisible();
  await openTrajectory(page);
  await expect(
    view(page)
      .getByText(/cloud-agent-goal-report/)
      .first(),
  ).toBeVisible();
});

test('an owner’s turn under a goal keeps the report folded under its reply', async ({
  page,
  request,
}) => {
  const own = { task_prompt: 'Make hello.txt', current_attempt_id: 1 };
  const started = {
    phase: 'started',
    context_injections: [{ producer: 'goal', items: 1, chars: 1900 }],
  };
  await configure(request, {
    jobs: { source: { ...own, state: 'running', conversation_state: 'running' } },
    threadEvents: {
      source: [
        event(1, 'lifecycle', started, 9),
        event(2, 'lifecycle', { phase: 'turn_started' }, 8),
      ],
    },
  });
  const expectNoProtocol = await watchFrames(page);
  await page.goto('/source');
  await expect(view(page).getByText('Make hello.txt')).toBeVisible();
  await outlineGone(page);
  await write(page, request);
  await finish(request, own);
  const report = view(page).getByText('What the agent reported');
  await expect(report).toBeVisible();
  await expect(view(page).getByRole('button', { name: 'Copy message' })).toHaveCount(2);
  await expectNoProtocol();

  // The stored reply is on the page before the log that says what its run was told.
  await page.route(/\/thread(\?|$)/, async (route) => {
    const response = await route.fetch();
    const thread = await response.json();
    const reply = { id: 90, role: 'assistant', content: TEXT, job_id: 'source', created_at: null };
    await route.fulfill({ response, json: { ...thread, messages: [...thread.messages, reply] } });
  });
  let read = () => {};
  const held = new Promise<void>((resolve) => (read = resolve));
  await page.route(/\/thread\/events/, async (route) => {
    await held;
    await route.continue();
  });
  await page.reload();
  await expect(view(page).locator('[data-block-key^="source:m"]').getByText(REPLY)).toBeVisible();
  await expect(report).toBeVisible();
  read();
  // The reply's row now comes from the log.
  await expect(
    view(page).locator('[data-block-key^="source:e"]').filter({ hasText: REPLY }),
  ).toBeVisible();
  await expect(report).toBeVisible();
  await expectNoProtocol();

  await report.click();
  await expect(view(page).getByText(EVIDENCE)).toBeVisible();
});
