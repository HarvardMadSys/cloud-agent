// A turn the platform started for a `/goal` (#1913): the page opens it with a note, and draws the
// reply without the report at its end, on every frame while it is written and after a reload.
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

/** Keeps what the page draws of the conversation on every frame. */
async function watchFrames(page: Page) {
  await page.evaluate(() => {
    const drawn = new Set<string>();
    Object.assign(window, { drawn });
    const look = () => {
      const chat = document.querySelector<HTMLElement>('[data-conversation]');
      if (chat) drawn.add(chat.innerText);
      requestAnimationFrame(look);
    };
    requestAnimationFrame(look);
  });
  return async () => page.evaluate(() => [...(window as unknown as { drawn: Set<string> }).drawn]);
}

async function finish(request: APIRequestContext) {
  await configure(request, {
    jobs: {
      source: {
        ...ROUND,
        state: 'succeeded',
        conversation_state: 'idle',
        finished_at: new Date().toISOString(),
        goal_report_parse: 'valid',
        goal_report_outcome: 'complete',
        goal_report_detail: REASON,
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
  await page.goto('/source');
  const note = view(page).getByText('Goal round 1 · automatic');
  await expect(note).toBeVisible();
  await outlineGone(page);
  const frames = await watchFrames(page);

  // Pieces that end inside the fence, inside its name and inside the JSON.
  const ends = [REPLY.length, 2, 5, 14, 40, 70, REPORT.length + 2].map((at, index) =>
    index ? REPLY.length + at : at,
  );
  for (const [index, end] of ends.entries()) {
    const from = index ? ends[index - 1] : 0;
    await emitEvents(request, [piece(10 + index, TEXT.slice(from, end))]);
    await page.waitForTimeout(150);
  }
  await expect(view(page).getByText(REPLY)).toBeVisible();
  await finish(request);
  await expect(view(page).getByRole('button', { name: 'Copy message' })).toHaveCount(1);
  const seen = await frames();
  expect(seen.some((text) => text.includes(REPLY))).toBe(true);
  expect(seen.filter((text) => PROTOCOL.test(text))).toEqual([]);

  await page.reload();
  await expect(note).toBeVisible();
  await expect(view(page).getByText(REPLY)).toBeVisible();
  expect(await view(page).innerText()).not.toMatch(PROTOCOL);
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
