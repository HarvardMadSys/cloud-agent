// A follow-up hands the transcript over from the finished turn to the one it starts, through reads
// that answer one by one. Each is held here in turn, and every painted frame is looked at.
import { type APIRequestContext, type Page } from '@playwright/test';
import {
  ago,
  configure,
  emit,
  emitRecords,
  noUnknownCalls,
  pill,
  release,
  STANDARD_ACTIVITY,
  state,
  view,
} from './fixture';
import { expect, test } from './network-change';
import { attempt, call, ends, grows, happened, opens, tells, text, type Part } from './turns';

const PROMPT = 'Add a test for the parser';
const CLOSING = 'Closing words';
/** What the server returns of a stored message with its conversation. */
const PREVIEW_CHARS = 4096;
const LINE =
  'The writer quoted every field, which broke the importer that reads the display of each record.';
const ANSWER = [
  '## What I found',
  ...Array.from({ length: 40 }, (_, index) => `Paragraph ${index + 1}: ${LINE}`),
  [
    '| Field | Before | After |',
    '|---|---|---|',
    ...Array.from({ length: 14 }, (_, index) => `| field ${index + 1} | quoted | plain |`),
  ].join('\n'),
  `${CLOSING}: ${LINE}`,
].join('\n\n');

const T0 = Date.parse('2026-10-17T00:00:05.000Z');
const at = (seconds: number) => new Date(T0 + seconds * 1000).toISOString();
/** Each finished turn's run was claimed this long before its container's first record. */
const CLAIMED_BEFORE = 20;
const claimed = (turn_no: number) => at(turn_no * 100 + 1 - CLAIMED_BEFORE);
/** From the claim to the workspace being ready, a second after that record. */
const SETUP = `Sandbox ready${CLAIMED_BEFORE + 1}s`;
const SETUP_ROW = '[data-block-key="source:e1:1"]';

/** A finished turn, with a second between any two things in it. */
function finishedTurn(job_id: string, turn_no: number) {
  let seconds = turn_no * 100;
  const next = (length: number | null = null) => {
    seconds += 1;
    return { started_at: at(seconds), duration_ms: length };
  };
  const spans = [
    happened('started', {}, next()),
    // It was ready a second after that record.
    happened('workspace_preparing', {}, next(0)),
    happened('turn_started', {}, next()),
    ...[1, 2, 3].flatMap((step) => [
      text(`I will look at part ${step}.`, next()),
      call('commandExecution', `ls part${step}`, 'done', next(1000)),
    ]),
    text(ANSWER, next()),
  ];
  const started_at = claimed(turn_no);
  return attempt(spans, { attempt_id: turn_no, job_id, turn_no, started_at });
}

/** The durable copies of a turn's replies, cut as the server cuts them. */
function storedReplies({ attempt_id, job_id, turn_no, spans }: ReturnType<typeof finishedTurn>) {
  return spans
    .filter(({ kind }) => kind === 'text')
    .map(({ no, output, started_at }) => {
      const words = String(output);
      const cut = words.length > PREVIEW_CHARS;
      return {
        id: 1000 * attempt_id + no,
        role: 'assistant',
        content: words.slice(0, PREVIEW_CHARS),
        content_length: words.length,
        content_truncated: cut,
        next_offset: cut ? PREVIEW_CHARS : null,
        job_id,
        turn_no,
        created_at: started_at,
        mid_turn: false,
      };
    });
}

/** Holds the answers to `matches` until `open`; `asked` settles at the first request. */
async function gate(page: Page, matches: RegExp) {
  let open!: () => void;
  const opened = new Promise<void>((resolve) => {
    open = resolve;
  });
  let ask!: () => void;
  const asked = new Promise<void>((resolve) => {
    ask = resolve;
  });
  await page.route(matches, async (route) => {
    ask();
    await opened;
    await route.fallback();
  });
  return { open, asked };
}

/** What a finished turn's own row says of its run. The conversation's rows leave out the start. */
const run = (turn_no: number) => ({ current_attempt_id: turn_no, started_at: claimed(turn_no) });

/** A conversation of `turns` finished turns, each with a long answer, and the turn after them. */
async function conversation(page: Page, request: APIRequestContext, turns: number) {
  const attempts = [finishedTurn('source', 1)];
  await configure(request, { jobs: { source: { repo: null, ...run(1) } } });
  if (turns === 2) {
    await request.post('/api/v1/agent/threads/thread-source/messages', {
      data: { prompt: 'Look at the writer too' },
      headers: { 'Idempotency-Key': 'second-turn' },
    });
    attempts.push(finishedTurn('followup-1', 2));
    await configure(request, {
      jobs: { 'followup-1': { state: 'succeeded', conversation_state: 'idle', ...run(2) } },
    });
  }
  const shown = turns === 2 ? 'followup-1' : 'source';
  const next = `followup-${turns}`;
  await configure(request, { changesLive: true, attempts });
  const replies = attempts.flatMap(storedReplies);
  await page.route(/\/thread(\?|$)/, async (route) => {
    const response = await route.fetch();
    const thread = await response.json();
    const of = (rows: { job_id: string }[], id: string) => rows.filter((row) => row.job_id === id);
    const messages = thread.jobs.flatMap(({ id }: { id: string }) => [
      ...of(thread.messages, id),
      ...of(replies, id),
    ]);
    const jobs = thread.jobs.map((row: object) => ({ ...row, started_at: undefined }));
    const json = { ...thread, jobs, messages, current_job_id: jobs.at(-1).id };
    await route.fulfill({ response, json });
  });
  return { shown, next };
}

interface Frame {
  height: number;
  /** How often the conversation draws the answers' table, and their last words. */
  tables: number;
  closings: number;
  /** What the first turn's setup row says. */
  setup: string | undefined;
  /** How far the sent message is drawn below the finished turn's last control. */
  gap: number | null;
  pill: string;
}

declare global {
  interface Window {
    painted: Frame[];
    shifts: number;
  }
}

/** Looks at the transcript after every painted frame, and adds up what the browser saw shift. */
async function watch(page: Page) {
  await page.evaluate(
    ([prompt, closing, setup]) => {
      window.painted = [];
      window.shifts = 0;
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries())
          window.shifts += (entry as PerformanceEntry & { value: number }).value;
      }).observe({ type: 'layout-shift' });
      const look = () => {
        const region = document.querySelector<HTMLElement>('[data-conversation]')!;
        const text = region.textContent ?? '';
        const sent = [...region.querySelectorAll('[data-sent-text]')].find(
          (message) => message.textContent === prompt,
        );
        const above = [...region.querySelectorAll('button, a')].filter(
          (control) =>
            control.textContent === 'View execution' &&
            sent &&
            control.compareDocumentPosition(sent) & Node.DOCUMENT_POSITION_FOLLOWING,
        );
        const last = above.at(-1);
        window.painted.push({
          height: region.scrollHeight,
          tables: region.querySelectorAll('table').length,
          closings: text.split(closing).length - 1,
          setup: region.querySelector(setup)?.textContent ?? undefined,
          gap:
            sent && last
              ? sent.getBoundingClientRect().top - last.getBoundingClientRect().bottom
              : null,
          pill:
            document.querySelector('[role="group"][aria-label="Run status"]')?.textContent ?? '',
        });
      };
      const { port1, port2 } = new MessageChannel();
      port1.onmessage = look;
      const tick = () => {
        port2.postMessage(null);
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    },
    [PROMPT, CLOSING, SETUP_ROW] as const,
  );
}

/**
 * How far from the end a scroll there leaves the transcript, once drawn. A row just opened holds
 * its place through the next layout change, which can undo a scroll no reader made.
 */
const scrolledToEnd = (page: Page) =>
  view(page).evaluate(async (region) => {
    region.scrollTo({ top: region.scrollHeight });
    for (let frame = 0; frame < 2; frame += 1) await new Promise(requestAnimationFrame);
    return region.scrollHeight - region.clientHeight - region.scrollTop;
  });

/** Lets the page draw what it has, and look at it. */
const drawn = (page: Page) =>
  page.evaluate(async () => {
    const seen = window.painted.length;
    while (window.painted.length < seen + 3) await new Promise(requestAnimationFrame);
  });

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await page.setViewportSize({ width: 1084, height: 685 });
});

test.afterEach(noUnknownCalls);

/** What the reader opens of each finished turn: a step, in Compact inside its stretch of work. */
const OPENED = {
  standard: [/^Run ls part1\b/],
  compact: [/^3 steps$/, /^Run ls part1\b/],
} as const;

for (const [turns, turn, level] of [
  [1, 'the first turn', 'standard'],
  [2, 'a later turn', 'standard'],
  [1, 'the first turn', 'compact'],
  [2, 'a later turn', 'compact'],
] as const) {
  test(`a follow-up keeps ${turn} whole, once and still (${level})`, async ({ page, request }) => {
    await page.addInitScript(([key, value]) => localStorage.setItem(key, value), [
      STANDARD_ACTIVITY[0],
      level,
    ] as const);
    const { shown, next } = await conversation(page, request, turns);
    const row = await gate(page, new RegExp(`/jobs/${next}(\\?|$)`));
    const thread = await gate(page, new RegExp(`/jobs/${next}/thread(\\?|$)`));
    const steps = await gate(page, new RegExp(`/jobs/${next}/thread/trajectory`));

    await page.goto(`/${shown}`);
    const finished = view(page).getByRole('region', { name: `Run ${turns}`, exact: true });
    await expect(finished.getByText(CLOSING)).toBeVisible();
    const opened = [];
    for (let no = 1; no <= turns; no += 1) {
      const run = view(page).getByRole('region', { name: `Run ${no}`, exact: true });
      for (const name of OPENED[level]) {
        const row = run.getByRole('button', { name });
        await row.click();
        await expect(row).toHaveAttribute('aria-expanded', 'true');
        opened.push((await row.elementHandle())!);
      }
    }
    // Only the first turn lists its sandbox's setup.
    await expect(view(page).locator(SETUP_ROW)).toHaveText(SETUP);
    await expect.poll(() => scrolledToEnd(page)).toBeLessThanOrEqual(1);
    // Reaching the end takes the button away, which the browser counts as a shift of its own.
    await expect(page.getByTitle('Back to bottom')).toHaveCount(0);
    const footer = finished.locator(`[data-block-key="${shown}:footer"]`);
    const footerHeight = (await footer.boundingBox())!.height;

    await configure(request, { delayMessage: true });
    const box = page.getByRole('textbox', { name: 'Add a follow-up' });
    await box.fill(PROMPT);
    await watch(page);
    await box.press('Enter');
    await expect.poll(async () => (await state(request)).pending).toContain('message');
    const sent = view(page).getByText(PROMPT, { exact: true });
    await expect(sent).toHaveCount(1);
    await drawn(page);

    await release(request, 'message');
    await expect(page).toHaveURL(new RegExp(`/${next}$`));
    await Promise.all([row.asked, thread.asked]);
    await drawn(page);

    // The new turn's row, on its own and again when the server says the turn has changed.
    const read = () => page.waitForResponse(new RegExp(`/jobs/${next}(\\?|$)`));
    const first = read();
    row.open();
    await first;
    const change = {
      id: next,
      thread_id: 'thread-source',
      revision: 1,
      state: 'queued',
      conversation_state: 'queued',
      published_pr_url: null,
    };
    const again = read();
    await emit(request, { job: next, changes: [{ event: 'job', data: change }] });
    await again;
    await drawn(page);

    thread.open();
    await steps.asked;
    await expect(view(page).locator(`[data-turn-key="${next}"]`)).toBeVisible();
    await drawn(page);

    const stream = page.waitForRequest(new RegExp(`/jobs/${next}/trajectory/stream`));
    steps.open();
    await stream;
    await drawn(page);
    await expect(sent).toHaveCount(1);
    await expect(view(page).getByText('Waiting to start', { exact: true })).toBeVisible();

    const { frames, shifts } = await page.evaluate(() => ({
      frames: window.painted,
      shifts: window.shifts,
    }));
    const whole = (frame: Frame) => frame.tables === turns && frame.closings === turns;
    expect(frames.filter((frame) => !whole(frame))).toEqual([]);
    expect(new Set(frames.map((frame) => frame.setup))).toEqual(new Set([SETUP]));
    const falls = frames.slice(1).map((frame, index) => frames[index].height - frame.height);
    expect(Math.max(...falls)).toBeLessThanOrEqual(footerHeight);
    expect(shifts).toBeLessThan(0.02);
    expect(frames.filter((frame) => frame.gap !== null)).not.toEqual([]);
    expect(frames.filter((frame) => frame.gap !== null && frame.gap < 0)).toEqual([]);
    expect(frames.filter((frame) => frame.gap !== null && frame.pill === 'Done')).toEqual([]);
    // What the reader opened is still the same element, and still open.
    for (const row of opened)
      expect(await row.evaluate((button) => button.isConnected && button.ariaExpanded)).toBe(
        'true',
      );
  });
}

test('a follow-up that fails gives the finished turn its state and its last rows back', async ({
  page,
  request,
}) => {
  const { shown } = await conversation(page, request, 1);
  await page.goto(`/${shown}`);
  const finished = view(page).getByRole('region', { name: 'Run 1', exact: true });
  await expect(finished.getByText(CLOSING)).toBeVisible();
  await expect(pill(page)).toHaveText('Done');
  const rows = () =>
    finished.evaluate((turn) => ({
      height: turn.getBoundingClientRect().height,
      text: (turn as HTMLElement).innerText,
    }));
  const before = await rows();

  await configure(request, { delayMessage: true });
  const box = page.getByRole('textbox', { name: 'Add a follow-up' });
  await box.fill(PROMPT);
  await box.press('Enter');
  await expect.poll(async () => (await state(request)).pending).toContain('message');
  await expect(pill(page)).toContainText('Queued');

  await release(request, 'message', true);
  await expect(
    page.getByRole('alert').filter({ hasText: 'Delayed operation failed' }),
  ).toBeVisible();
  await expect(pill(page)).toHaveText('Done');
  await expect(box).toHaveValue(PROMPT);
  await expect(view(page).getByRole('region', { name: 'Run 2', exact: true })).toHaveCount(0);
  expect(await rows()).toEqual(before);
});

test('the turn a follow-up starts shows its setup clock and a command’s output', async ({
  page,
  request,
}) => {
  await page.addInitScript(([key, level]) => localStorage.setItem(key, level), STANDARD_ACTIVITY);
  await conversation(page, request, 1);
  await page.goto('/source');
  await expect(view(page).locator(SETUP_ROW)).toHaveText(SETUP);
  const box = page.getByRole('textbox', { name: 'Add a follow-up' });
  await box.fill(PROMPT);
  await box.press('Enter');
  await expect(view(page).locator('[data-turn-key="followup-1"]')).toBeVisible();

  const started_at = ago(30);
  const run = view(page).getByRole('region', { name: 'Run 2', exact: true });
  const status = run.getByRole('status', { name: 'Agent status' });
  const running = { state: 'running', conversation_state: 'running', revision: 2 };
  await configure(request, {
    jobs: { 'followup-1': { ...running, started_at, current_attempt_id: 2 } },
    attempts: [attempt([], { attempt_id: 2, job_id: 'followup-1', turn_no: 2, started_at })],
  });
  const data = { id: 'followup-1', thread_id: 'thread-source', published_pr_url: null, ...running };
  await emit(request, { job: 'followup-1', changes: [{ event: 'job', data }] });
  await expect(status).toHaveText('Setting up sandbox…');

  const timer = run.getByRole('timer', { name: 'Elapsed activity time' });
  expect(Number.parseInt(await timer.innerText(), 10)).toBeGreaterThanOrEqual(30);
  const send = (part: Part, no: number) => emitRecords(request, [tells(no, part)], 'followup-1');
  await send(happened('started'), 1);
  await send(happened('workspace_preparing'), 2);
  await send(happened('turn_started'), 3);
  const command = call('commandExecution', 'make', null);
  await emitRecords(request, [opens(4, command)], 'followup-1');
  await expect(status).toHaveText('Running make');
  const height = () => view(page).evaluate((region) => region.scrollHeight);
  const before = await height();
  await emitRecords(request, [grows(4, 'step 1\nstep 2\n')], 'followup-1');
  const output = run.locator('[data-step-result] [aria-hidden]');
  await expect(output).toHaveText('step 2');
  expect(await height()).toBe(before);

  // It ends, and the next message makes it a stored turn.
  const ended = ends(4, { output: 'step 2', facts: { exit_code: 0 } });
  await emitRecords(request, [ended], 'followup-1');
  await send(text('It is built.'), 5);
  await configure(request, {
    jobs: { 'followup-1': { state: 'succeeded', conversation_state: 'idle', revision: 3 } },
  });
  await expect(pill(page)).toContainText('Done');
  await box.fill('And run it');
  await box.press('Enter');
  await expect(view(page).locator('[data-turn-key="followup-2"]')).toBeVisible();
  await expect(run.getByText('It is built.')).toHaveCount(1);
  // Its command's row holds the result now, and nothing a running call shows.
  await expect(run.getByRole('button', { name: /^Run make\b/ })).toHaveCount(1);
  await expect(output).toHaveCount(0);
  await expect(run.getByRole('timer')).toHaveCount(0);
  await expect(view(page).locator(SETUP_ROW)).toHaveText(SETUP);
});
