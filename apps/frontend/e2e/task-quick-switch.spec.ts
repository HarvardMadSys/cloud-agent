import { type APIRequestContext, type Page } from '@playwright/test';
import { configure, emit, event, hold, noUnknownCalls, recordApi } from './fixture';
import { expect, test } from './network-change';

// Clicking through the task list: a task shows its conversation with the click, also one that has
// never been opened, because the list reads the newest ones ahead (`tasksAhead.ts`). Everything
// from the server is held from some point on, so what a page shows after it was there before.

const NAMES = ['alpha', 'bravo', 'charlie', 'delta', 'echo', 'foxtrot'] as const;
type Task = (typeof NAMES)[number];
const titled = (task: Task) => `Task ${task}`;
const saying = (task: Task) => `Said in ${task}.`;
/** Two turns with far more text than fits on the page, and then a short one. */
const TURNS = 9;
const LONG = Array.from({ length: 60 }, (_, line) => `Line ${line + 1} of a long reply.`);
const RUNNING = { state: 'running', conversation_state: 'running', current_attempt_id: 1 };

const said = (job: string, id: number, text: string, turn = 1) => ({
  ...event(id, 'message', { text }),
  job_id: job,
  turn_no: turn,
});

async function write(request: APIRequestContext, running: Task[] = []) {
  const tasks = NAMES.map((task) => {
    const fields = { title: titled(task), thread_id: `thread-${task}`, task_prompt: task };
    return [task, { ...fields, ...(running.includes(task) ? RUNNING : {}) }];
  });
  const events = NAMES.map((task) => [task, [said(task, 1, saying(task))]]);
  await configure(request, {
    jobs: Object.fromEntries(tasks),
    threadEvents: {
      source: [said('source', 1, 'Said in the first task.')],
      ...Object.fromEntries(events),
    },
  });
}

const row = (page: Page, name: string) =>
  page.locator('#agents-sidebar').getByRole('link', { name, exact: true });
const reply = (page: Page, text: string) =>
  page.locator('[data-conversation]').getByText(text, { exact: true });
const box = (page: Page) => page.getByLabel('Add a follow-up', { exact: true });

const tasksOf = (lines: string[], path: (task: Task) => string) =>
  NAMES.filter((task) => lines.some((line) => line.includes(path(task))));

/** Opens a task that is not one of `NAMES`, and waits until those have been read ahead. */
async function openFirst(page: Page) {
  const asked = recordApi(page);
  const answered: string[] = [];
  page.on('requestfinished', (sent) => answered.push(sent.url()));
  await page.goto('/source');
  await expect(reply(page, 'Said in the first task.')).toBeVisible();
  await expect
    .poll(() => tasksOf(answered, (task) => `/jobs/${task}/thread/events`))
    .toEqual([...NAMES]);
  return { asked, answered };
}

const holdServer = (page: Page) =>
  hold(page, (url) => url.pathname.startsWith('/api/') || url.searchParams.has('_rsc'));

interface Frame {
  title: string;
  said: string[];
  outline: boolean;
}

/** Records what each frame of the page shows, from now on. */
async function watchFrames(page: Page) {
  await page.evaluate((lines) => {
    const frames: object[] = [];
    Object.assign(window, { frames });
    const look = () => {
      const workspace = document.querySelector('#agents-workspace')!;
      const text = workspace.textContent ?? '';
      frames.push({
        title: workspace.querySelector('h1')?.textContent ?? '',
        said: lines.filter((line) => text.includes(line)),
        outline: workspace.querySelector('[data-task-opening]') !== null,
      });
      requestAnimationFrame(look);
    };
    look();
  }, NAMES.map(saying));
  return () => page.evaluate(() => (window as unknown as { frames: Frame[] }).frames);
}

/** Every frame shows one task whole: never an outline, or a conversation under another's title. */
function expectWholeTasks(frames: Frame[]) {
  for (const frame of frames) {
    const task = NAMES.find((name) => frame.title.includes(titled(name)));
    expect(frame).toMatchObject({ said: task ? [saying(task)] : [], outline: false });
  }
}

test.afterEach(noUnknownCalls);

test('each task in the list opens with its conversation, before it has ever been visited', async ({
  page,
  request,
}) => {
  await write(request);
  await openFirst(page);
  const server = holdServer(page);
  const frames = await watchFrames(page);
  for (const task of NAMES) {
    await row(page, titled(task)).click();
    await expect(reply(page, saying(task))).toBeVisible();
    await expect(page.getByRole('heading', { level: 1, name: titled(task) })).toBeVisible();
    await expect(box(page)).toBeEnabled();
  }
  expectWholeTasks(await frames());
  expect(server.held.filter((url) => url.includes('_rsc'))).toEqual([]);
});

test('quick clicks end on the last task, and none shows what belongs to another', async ({
  page,
  request,
}) => {
  await write(request);
  const { asked } = await openFirst(page);
  await row(page, titled('bravo')).click();
  await expect(reply(page, saying('bravo'))).toBeVisible();
  await box(page).fill('A draft for bravo');
  const server = holdServer(page);
  const frames = await watchFrames(page);
  const before = asked.length;
  // Without a wait between them, over and over in no order of the list.
  const clicks: Task[] = ['echo', 'alpha', 'foxtrot', 'charlie', 'delta', 'alpha', 'echo'];
  for (const task of [...clicks, ...clicks, 'charlie'] as Task[])
    await row(page, titled(task)).click();
  await expect(page).toHaveURL(/\/charlie$/);
  await expect(reply(page, saying('charlie'))).toBeVisible();
  await expect(box(page)).toHaveValue('');
  await row(page, titled('bravo')).click();
  await expect(box(page)).toHaveValue('A draft for bravo');
  expectWholeTasks(await frames());
  // The tasks clicked past sent little: what a page shows beside its conversation waits.
  await expect
    .poll(() => tasksOf(asked.slice(before), (task) => `/jobs/${task}/usage`))
    .toContain('bravo');
  const usage = asked.slice(before).filter((line) => line.endsWith('/usage'));
  expect(usage.length).toBeLessThan(clicks.length);
  server.release();
});

test('reading ahead asks for conversations alone, and a running one goes on from there', async ({
  page,
  request,
}) => {
  await write(request, ['alpha', 'bravo']);
  const receipts: string[] = [];
  page.on('request', (sent) => {
    if (sent.url().endsWith('/read-receipts')) receipts.push(sent.postData() ?? '');
  });
  const { asked } = await openFirst(page);
  const ofTasks = asked.filter((line) => NAMES.some((task) => line.includes(`/jobs/${task}`)));
  const reads = /^GET \/api\/v1\/agent\/jobs\/\w+($|\/thread\?|\/thread\/events\?)/;
  expect(ofTasks.filter((line) => !reads.test(line))).toEqual([]);
  expect(asked.filter((line) => line.includes('/threads/thread-alpha/messages'))).toEqual([]);
  expect(tasksOf(receipts, (task) => task)).toEqual([]);

  // More was said since it was read ahead.
  await emit(request, { job: 'alpha', events: [said('alpha', 2, 'Said while away.')] });
  const events = hold(page, (url) => url.pathname.endsWith('/jobs/alpha/thread/events'));
  await row(page, titled('alpha')).click();
  await expect(reply(page, saying('alpha'))).toBeVisible();
  await expect(reply(page, 'Said while away.')).toHaveCount(0);
  events.release();
  await expect(reply(page, 'Said while away.')).toBeVisible();
  await expect.poll(async () => (await emit(request, { job: 'alpha' })).streams).toBeGreaterThan(0);
  await emit(request, { job: 'alpha', events: [said('alpha', 3, 'Said on its stream.')] });
  await expect(reply(page, 'Said on its stream.')).toBeVisible();
  const lines = [saying('alpha'), 'Said while away.', 'Said on its stream.'];
  const shown = await page.locator('[data-conversation]').innerText();
  const places = lines.map((line) => shown.indexOf(line));
  expect(places).toEqual([...places].sort((a, b) => a - b));
  for (const line of lines) await expect(reply(page, line)).toHaveCount(1);
  expect((await emit(request, { job: 'bravo' })).streams).toBe(0);
});

test('a task that went on is read again in the list, and opens at its new turn', async ({
  page,
  request,
}) => {
  await write(request);
  await configure(request, { changesLive: true });
  const { answered } = await openFirst(page);
  const sent = await request.post('/api/v1/agent/threads/thread-delta/messages', {
    data: { prompt: 'Asked elsewhere.' },
    headers: { 'Idempotency-Key': 'elsewhere' },
  });
  const { job } = await sent.json();
  await emit(request, { job: job.id, changes: [{ event: 'job', data: job }] });
  await expect(row(page, titled('delta'))).toHaveAttribute('href', `/${job.id}`);
  await expect
    .poll(() => answered.some((url) => url.includes(`/jobs/${job.id}/thread/events`)))
    .toBe(true);
  const server = holdServer(page);
  await row(page, titled('delta')).click();
  await expect(reply(page, 'Asked elsewhere.')).toBeVisible();
  await expect(reply(page, saying('delta'))).toBeVisible();
  server.release();
});

test('a long conversation shows its end at once, and its earlier turns join without moving it', async ({
  page,
  request,
}) => {
  const turns = Array.from({ length: TURNS }, (_, index) => index + 1);
  const jobs = turns.map((turn) => {
    const fields = { title: 'A long task', thread_id: 'thread-long', turn_no: turn };
    return [`long-${turn}`, { ...fields, task_prompt: `Question ${turn}` }];
  });
  const log = turns.flatMap((turn) => {
    const text = [...LONG, `Answer ${turn}.`].join('\n\n');
    return [said(`long-${turn}`, turn, text, turn)];
  });
  await configure(request, {
    jobs: Object.fromEntries(jobs),
    threadEvents: {
      source: [said('source', 1, 'Said in the first task.')],
      [`long-${TURNS}`]: log,
    },
  });
  // Without the page's entrance, whose slide moves everything a little.
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto(`/long-${TURNS}`);
  await expect(reply(page, `Answer ${TURNS}.`)).toBeVisible();
  await row(page, 'Source conversation').click();
  await expect(reply(page, 'Said in the first task.')).toBeVisible();

  await page.evaluate((last) => {
    const seen: { top: number; turns: number }[] = [];
    Object.assign(window, { seen });
    // After each frame is painted, so once the page has gone to the end.
    const { port1, port2 } = new MessageChannel();
    port1.onmessage = () => {
      const view = document.querySelector('[data-conversation]');
      const lines = [...(view?.querySelectorAll('p') ?? [])];
      const end = lines.find((line) => line.textContent === last);
      if (end)
        seen.push({
          top: Math.round(end.getBoundingClientRect().top),
          turns: lines.filter((line) => line.textContent?.startsWith('Answer ')).length,
        });
      requestAnimationFrame(() => port2.postMessage(null));
    };
    port2.postMessage(null);
  }, `Answer ${TURNS}.`);
  const holding = holdServer(page);
  await row(page, 'A long task').last().click();
  await expect(page.locator('[data-conversation]').getByText(/^Answer \d\.$/)).toHaveCount(TURNS);
  const seen = await page.evaluate(
    () => (window as unknown as { seen: { top: number; turns: number }[] }).seen,
  );
  expect(seen[0].turns).toBeLessThan(TURNS);
  expect(new Set(seen.map(({ top }) => top)).size).toBe(1);
  await reply(page, 'Question 1').scrollIntoViewIfNeeded();
  await expect(reply(page, 'Question 1')).toBeInViewport();
  holding.release();
});

test('after an answer that there were too many requests, nothing is read ahead', async ({
  page,
  request,
}) => {
  await write(request);
  let refused = 0;
  await page.route('**/api/v1/agent/jobs/*/thread?*', async (route) => {
    // The first read of a task that is not on the page.
    if (refused || route.request().url().includes('/jobs/source/')) return route.fallback();
    refused += 1;
    await route.fulfill({ status: 429, headers: { 'Retry-After': '60' } });
  });
  const api = recordApi(page);
  const ahead = () =>
    tasksOf(
      api.filter((line) => line.includes('/thread?')),
      (task) => `/jobs/${task}/`,
    );
  await page.goto('/source');
  await expect(reply(page, 'Said in the first task.')).toBeVisible();
  await expect.poll(() => refused).toBe(1);
  await page.waitForTimeout(3_000);
  // The two read at once, one of them refused.
  expect(ahead().length).toBeLessThan(4);

  // Neither is anything after a reload, and a task that is pointed at is read all the same.
  api.length = 0;
  await page.reload();
  await expect(reply(page, 'Said in the first task.')).toBeVisible();
  await page.waitForTimeout(3_000);
  expect(ahead()).toEqual([]);
  await row(page, titled('foxtrot')).hover();
  await expect.poll(ahead).toEqual(['foxtrot']);
  await row(page, titled('foxtrot')).click();
  await expect(reply(page, saying('foxtrot'))).toBeVisible();
});
