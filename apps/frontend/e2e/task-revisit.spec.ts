import { type APIRequestContext, type Page, type Request } from '@playwright/test';
import {
  configure,
  emit,
  event,
  hold,
  noUnknownCalls,
  readNothingAhead,
  recordApi,
} from './fixture';
import { expect, test } from './network-change';

// Opening a task again: its content is there with the click, and what changed is read behind it.

type Task = 'source' | 'other';
const NAMES = { source: 'Source conversation', other: 'Other conversation' } as const;
const SAID = { source: 'Said in the source task.', other: 'Said in the other task.' } as const;

function said(task: Task, id: number, text: string) {
  return { ...event(id, 'message', { text }), job_id: task };
}

async function write(request: APIRequestContext, jobs: Record<string, unknown> = {}) {
  await configure(request, {
    jobs,
    threadEvents: {
      source: [said('source', 1, SAID.source)],
      other: [said('other', 1, SAID.other)],
    },
  });
}

const row = (page: Page, task: Task) =>
  page.locator('#agents-sidebar').getByRole('link', { name: NAMES[task], exact: true });
const reply = (page: Page, text: string) => page.getByText(text, { exact: true });

/** The task's page, read. */
async function shows(page: Page, task: Task) {
  await expect(page).toHaveURL(new RegExp(`/${task}$`));
  await expect(page.getByRole('heading', { level: 1, name: NAMES[task] })).toBeVisible();
  await expect(reply(page, SAID[task])).toBeVisible();
}

/** The API and every route's payload. */
const fromServer = (url: URL) => url.pathname.startsWith('/api/') || url.searchParams.has('_rsc');

/** Records what each frame of the page shows, from now on. */
async function watchFrames(page: Page, says: string[] = Object.values(SAID)) {
  await page.evaluate((lines) => {
    const frames: { title: string; said: string[]; outline: boolean }[] = [];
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
  }, says);
  return () =>
    page.evaluate(
      () =>
        (window as unknown as { frames: { title: string; said: string[]; outline: boolean }[] })
          .frames,
    );
}

test.afterEach(noUnknownCalls);

test('a task seen before shows with everything from the server held back: by its row, Back and Forward', async ({
  page,
  request,
}) => {
  await write(request);
  await page.goto('/source');
  await shows(page, 'source');
  await row(page, 'other').click();
  await shows(page, 'other');
  await expect(page.locator('[data-task-opening]')).toHaveCount(0);

  const frames = await watchFrames(page);
  const server = hold(page, fromServer);
  await row(page, 'source').click();
  await shows(page, 'source');
  await expect(row(page, 'source')).toBeFocused();
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeEnabled();
  await page.goBack();
  await shows(page, 'other');
  await page.goForward();
  await shows(page, 'source');

  // Every frame is one of the two tasks whole, never an outline or one under the other's title.
  for (const frame of await frames()) {
    expect(frame.outline).toBe(false);
    const task = frame.title.includes(NAMES.source) ? 'source' : 'other';
    expect(frame.title).toContain(NAMES[task]);
    expect(frame.said).toEqual([SAID[task]]);
  }
  expect(server.held.filter((url) => url.includes('_rsc'))).toEqual([]);

  // Read again behind it, and only what came after the events at hand.
  const api = recordApi(page);
  await emit(request, { job: 'source', events: [said('source', 2, 'Added since.')] });
  server.release();
  await expect(reply(page, 'Added since.')).toBeVisible();
  await expect(reply(page, SAID.source)).toHaveCount(1);
  expect(api.filter((line) => line.includes('/jobs/source/thread/events'))).toEqual([
    'GET /api/v1/agent/jobs/source/thread/events?after=1&limit=1000&replaced_pieces=false',
  ]);
});

test('a running task goes on where it was left, with no line missing or twice', async ({
  page,
  request,
}) => {
  await write(request, {
    source: { state: 'running', conversation_state: 'running', current_attempt_id: 1 },
  });
  const streams: (string | null)[] = [];
  page.on('request', (sent) => {
    const url = new URL(sent.url());
    if (url.pathname.endsWith('/jobs/source/stream')) streams.push(url.searchParams.get('after'));
  });
  await page.goto('/source');
  await shows(page, 'source');
  await expect
    .poll(async () => (await emit(request, { job: 'source' })).streams)
    .toBeGreaterThan(0);
  await emit(request, { job: 'source', events: [said('source', 2, 'While watched.')] });
  await expect(reply(page, 'While watched.')).toBeVisible();

  await row(page, 'other').click();
  await shows(page, 'other');
  await expect.poll(async () => (await emit(request, { job: 'source' })).streams).toBe(0);
  await emit(request, { job: 'source', events: [said('source', 3, 'While away.')] });

  const events = hold(page, (url) => url.pathname.endsWith('/jobs/source/thread/events'));
  await row(page, 'source').click();
  await shows(page, 'source');
  await expect(reply(page, 'While watched.')).toBeVisible();
  await expect.poll(() => events.held.length).toBeGreaterThan(0);
  expect(streams).toHaveLength(1);
  events.release();
  await expect(reply(page, 'While away.')).toBeVisible();
  await expect
    .poll(async () => (await emit(request, { job: 'source' })).streams)
    .toBeGreaterThan(0);
  await emit(request, { job: 'source', events: [said('source', 4, 'On its stream again.')] });
  await expect(reply(page, 'On its stream again.')).toBeVisible();
  for (const line of [SAID.source, 'While watched.', 'While away.'])
    await expect(reply(page, line)).toHaveCount(1);
  expect(streams).toEqual(['1', '3']);
});

test('a task that started another turn while away shows what it had, then goes on to that turn', async ({
  page,
  request,
}) => {
  await write(request);
  await readNothingAhead(page);
  await configure(request, { changesLive: true });
  await page.goto('/source');
  await shows(page, 'source');
  await row(page, 'other').click();
  await shows(page, 'other');

  const sent = await request.post('/api/v1/agent/threads/thread-source/messages', {
    data: { prompt: 'Asked while away.' },
    headers: { 'Idempotency-Key': 'while-away' },
  });
  const { job } = await sent.json();
  await emit(request, { job: job.id, changes: [{ event: 'job', data: job }] });
  await expect(row(page, 'source')).toHaveAttribute('href', `/${job.id}`);

  const frames = await watchFrames(page);
  const routes: string[] = [];
  page.on('request', (made) => {
    if (new URL(made.url()).searchParams.has('_rsc')) routes.push(made.url());
  });
  const thread = hold(page, (url) => url.pathname.endsWith(`/jobs/${job.id}/thread`));
  await row(page, 'source').click();
  await expect(page).toHaveURL(new RegExp(`/${job.id}$`));
  await expect(reply(page, SAID.source)).toBeVisible();
  await expect.poll(() => thread.held.length).toBeGreaterThan(0);
  await expect(reply(page, 'Asked while away.')).toHaveCount(0);
  thread.release();
  await expect(reply(page, 'Asked while away.')).toBeVisible();
  await expect(reply(page, SAID.source)).toHaveCount(1);
  for (const { title, said: lines, outline } of await frames()) {
    expect(outline).toBe(false);
    expect(lines).toEqual([SAID[title.includes(NAMES.source) ? 'source' : 'other']]);
  }
  expect(routes).toEqual([]);
});

test('a link between tasks moves the page as a row does', async ({ page, request }) => {
  await write(request);
  await page.route('**/api/v1/agent/jobs/other/thread?*', async (route) => {
    const response = await route.fetch();
    const forked_from = { job_id: 'source', title: NAMES.source };
    await route.fulfill({ response, json: { ...(await response.json()), forked_from } });
  });
  await page.goto('/source');
  await shows(page, 'source');
  await row(page, 'other').click();
  await shows(page, 'other');

  const frames = await watchFrames(page);
  const server = hold(page, fromServer);
  const header = page.locator('header.agent-conversation-header');
  await header.getByRole('link', { name: NAMES.source, exact: true }).click();
  await shows(page, 'source');
  for (const { outline } of await frames()) expect(outline).toBe(false);
  expect(server.held.filter((url) => url.includes('_rsc'))).toEqual([]);
  server.release();
});

test('a section on its way and a task give way to each other, whichever is clicked last', async ({
  page,
  request,
}) => {
  await write(request);
  await page.route(
    (url) =>
      url.pathname === '/api/v1/agent/sessions' && url.searchParams.get('archived') === 'true',
    (route) => route.fulfill({ json: { sessions: [], total: 0, next_cursor: null, projects: [] } }),
  );
  const section = hold(page, (url) => url.pathname === '/archived' && url.searchParams.has('_rsc'));
  const routes: string[] = [];
  page.on('request', (sent) => {
    const { pathname, searchParams } = new URL(sent.url());
    if (searchParams.has('_rsc') && /^\/(source|other)$/.test(pathname)) routes.push(pathname);
  });
  const archived = page.locator('#agents-sidebar').getByRole('link', { name: 'Archived' });
  const heading = page.getByRole('heading', { level: 1, name: 'Archived tasks' });
  const openSection = async () => {
    await archived.click();
    await expect(heading).toBeVisible();
    await expect(archived).toHaveAttribute('aria-current', 'page');
  };
  const givesWayTo = async (task: Task) => {
    const frames = await watchFrames(page);
    await row(page, task).click();
    await shows(page, task);
    await expect(heading).toHaveCount(0);
    await expect(row(page, task)).toHaveAttribute('aria-current', 'page');
    for (const { outline } of await frames()) expect(outline).toBe(false);
  };
  await page.goto('/source');
  await shows(page, 'source');
  // From here the address is at another task than the router's own segment.
  await row(page, 'other').click();
  await shows(page, 'other');

  await openSection();
  await givesWayTo('source');
  await row(page, 'other').click();
  await openSection();
  await expect(page).toHaveURL(/\/other$/);
  // The task still shown. The section's answer, late, then takes the page nowhere.
  await givesWayTo('other');
  const forSection = (sent: Request) => new URL(sent.url()).pathname === '/archived';
  // The router closes some of these streams itself once it has read them.
  const answered = Promise.race([
    page.waitForEvent('requestfinished', forSection),
    page.waitForEvent('requestfailed', forSection),
  ]);
  section.release();
  await answered;
  await page.evaluate(() => new Promise((resolve) => requestIdleCallback(resolve)));
  await shows(page, 'other');

  await row(page, 'source').click();
  await openSection();
  await expect(page).toHaveURL(/\/archived$/);
  expect(routes).toEqual([]);
  await page.goBack();
  await shows(page, 'source');
  await expect(heading).toHaveCount(0);
});

for (const [answer, status, heading] of [
  ['is gone', 404, 'Task not found'],
  ['may no longer be read', 403, 'Could not load this task'],
] as const) {
  test(`a task that ${answer} since gives its place to that answer, and is not shown again`, async ({
    page,
    request,
  }) => {
    // An address of a task's form: any other says "Page not found" instead.
    const id = 'ajob_c3';
    const words = 'Said in the third task.';
    await write(request, { [id]: { title: 'Third conversation' } });
    await emit(request, {
      job: id,
      events: [{ ...event(1, 'message', { text: words }), job_id: id }],
    });
    await page.goto(`/${id}`);
    await expect(reply(page, words)).toBeVisible();
    await row(page, 'other').click();
    await shows(page, 'other');

    let refuse!: () => void;
    const refused = new Promise<void>((resolve) => (refuse = resolve));
    await page.route(new RegExp(`/jobs/${id}`), async (route) => {
      await refused;
      await route.fulfill({ status, json: { detail: 'No such task' } });
    });
    await page.goBack();
    await expect(reply(page, words)).toBeVisible();
    refuse();
    await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
    await expect(reply(page, words)).toHaveCount(0);

    await page.goForward();
    await shows(page, 'other');
    const frames = await watchFrames(page, [words]);
    await page.goBack();
    await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
    for (const frame of await frames()) expect(frame.said).toEqual([]);
  });
}

test('going between tasks faster than they answer never puts one under the other’s title', async ({
  page,
  request,
}) => {
  await write(request);
  await page.goto('/source');
  await shows(page, 'source');
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: 6 });
  const frames = await watchFrames(page);
  const server = hold(page, fromServer);
  // Two clicks in one task of the page, so the first opening has not been drawn at the second.
  for (const order of [['other', 'source'], ['other'], ['source', 'other'], ['source']] as const) {
    await page.evaluate(
      (names) => {
        for (const name of names) {
          const links = document.querySelectorAll<HTMLAnchorElement>('#agents-sidebar a');
          [...links].find((link) => link.getAttribute('aria-label') === name)!.click();
        }
      },
      order.map((task) => NAMES[task]),
    );
    await expect(page).toHaveURL(new RegExp(`/${order.at(-1)}$`));
  }
  await shows(page, 'source');
  server.release();
  await row(page, 'other').click();
  await shows(page, 'other');
  for (const frame of await frames()) {
    const others = frame.title.includes(NAMES.source) ? SAID.other : SAID.source;
    expect(frame.said).not.toContain(others);
  }
});

test('a task the page moved to is announced, and is the one a reload opens', async ({
  page,
  request,
}) => {
  await write(request);
  await page.goto('/source');
  await shows(page, 'source');
  // Next's own, which reads the title at each move.
  const announced = page.locator('#__next-route-announcer__');
  await expect(announced).toHaveText('');
  await row(page, 'other').click();
  await shows(page, 'other');
  await expect(announced).toHaveText(/^Other conversation/);
  await page.goBack();
  await shows(page, 'source');
  await expect(announced).toHaveText(/^Source conversation/);
  await page.goForward();
  await shows(page, 'other');
  await page.reload();
  await shows(page, 'other');
  await page.goBack();
  await shows(page, 'source');

  // To a page of another route and back.
  await page.getByRole('link', { name: 'New task' }).first().click();
  await expect(page).toHaveURL(/\/$/);
  await page.goBack();
  await shows(page, 'source');
});

test('moving down the list reads nothing; resting reads one task, and the open nothing more', async ({
  page,
  request,
}) => {
  await write(request);
  await readNothingAhead(page);
  await configure(request, { changesLive: true });
  const api = recordApi(page);
  await page.goto('/source');
  await shows(page, 'source');
  // The page's own read, and the one after the change stream's first word, which may come first.
  const read = 'GET /api/v1/agent/jobs/source?include_resources=false';
  await expect.poll(() => api.filter((line) => line === read).length).toBeGreaterThan(1);
  const reads = () => api.filter((line) => line.includes('/jobs/other')).sort();

  const bounds = (await row(page, 'other').boundingBox())!;
  const x = bounds.x + bounds.width / 2;
  await page.mouse.move(x, bounds.y - 60);
  await page.mouse.move(x, bounds.y + bounds.height + 60, { steps: 12 });
  await page.waitForTimeout(400);
  expect(reads()).toEqual([]);

  const ahead = [
    'GET /api/v1/agent/jobs/other/thread/events?after=0&limit=1000&replaced_pieces=false',
    'GET /api/v1/agent/jobs/other/thread?anchor=true',
    'GET /api/v1/agent/jobs/other?include_resources=false',
  ];
  await row(page, 'other').hover();
  await expect.poll(reads).toEqual(ahead);

  const again = hold(page, (url) => /\/jobs\/other(\?|\/thread$|\/thread\/)/.test(url.href));
  await row(page, 'other').click();
  await shows(page, 'other');
  await expect(page.locator('[data-task-opening]')).toHaveCount(0);
  expect(again.held).toEqual([]);
});

test('the new-task page loads the task page’s code while idle, and a row its route', async ({
  page,
  request,
}) => {
  await write(request);
  const taskPage = (path: string) => decodeURIComponent(path).includes('/[jobId]/page-');
  const scripts: string[] = [];
  const routes: string[] = [];
  page.on('request', (sent) => {
    const url = new URL(sent.url());
    if (url.pathname.endsWith('.js')) scripts.push(url.pathname);
    // The sidebar's link to Archived asks for its own.
    if (url.searchParams.has('_rsc') && url.pathname !== '/archived') routes.push(url.pathname);
  });
  await page.goto('/');
  await expect.poll(() => routes).toEqual(['/ajob_0']);
  await expect.poll(() => scripts.filter(taskPage)).toHaveLength(1);

  await row(page, 'source').hover();
  await expect.poll(() => routes).toEqual(['/ajob_0', '/source']);
  // The open takes that answer, and loads no more of the task page.
  await row(page, 'source').click();
  await shows(page, 'source');
  expect(routes).toEqual(['/ajob_0', '/source']);
  expect(scripts.filter(taskPage)).toHaveLength(1);
});
