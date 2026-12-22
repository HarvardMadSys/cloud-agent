import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Where the Trajectory's step list stands while a run adds steps and while a
// filter narrows it: it follows its end, holds the reader's place, and keeps a
// row where it was. Only a browser scrolls, so all of it is measured here, at
// the size where the list had the least room.

const COMMAND = 'npm run build';

/** One stored event, recorded `secondsAgo` before now. */
function stored(id: number, event_type: string, payload: object, secondsAgo = 0) {
  return {
    id,
    seq: id,
    attempt_id: 1,
    job_id: 'source',
    turn_no: 1,
    event_type,
    payload,
    created_at: new Date(Date.now() - secondsAgo * 1000).toISOString(),
  };
}

/** Call `index` and its result. Ids leave room for later events. */
function call(index: number, { failed = false, secondsAgo = 0 } = {}) {
  const id = 100 + index * 2;
  return [
    stored(id, 'tool_use', { id: `c${index}`, name: 'Bash', input: { command: `part ${index}` } }),
    stored(id + 1, 'tool_result', { tool_use_id: `c${index}`, content: 'ok', is_error: failed }),
  ].map((event) => ({
    ...event,
    created_at: new Date(Date.now() - secondsAgo * 1000).toISOString(),
  }));
}

/** Forty calls, of which the twentieth and the thirtieth fail. */
const CALLS = 40;
function history() {
  return [
    stored(1, 'lifecycle', { phase: 'workspace_ready' }, 300),
    stored(2, 'lifecycle', { phase: 'turn_started' }, 299),
    ...Array.from({ length: CALLS }, (_, index) =>
      call(index, { failed: index === 20 || index === 30, secondsAgo: 280 - index * 5 }),
    ).flat(),
  ];
}

const running = {
  state: 'running',
  conversation_state: 'running',
  current_attempt_id: 1,
  started_at: new Date(Date.now() - 300_000).toISOString(),
};

async function configure(request: APIRequestContext, config: object) {
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
}

async function emit(request: APIRequestContext, events: unknown[]) {
  await expect(async () => {
    const response = await request.post('/__fixture/emit', { data: { job: 'source' } });
    expect((await response.json()).streams).toBeGreaterThan(0);
  }).toPass();
  const response = await request.post('/__fixture/emit', { data: { job: 'source', events } });
  expect(response.ok()).toBe(true);
}

const view = (page: Page) => page.getByRole('region', { name: 'Task progress', exact: true });
const row = (page: Page, index: number) =>
  page.locator(`[data-step-key="tool:source:1:c${index}"]`);
const newSteps = (page: Page) => page.getByRole('button', { name: /new steps?$/ });
const chip = (page: Page, name: RegExp) =>
  page.getByRole('group', { name: 'Show only' }).getByRole('button', { name });

async function box(locator: Locator) {
  const found = await locator.boundingBox();
  if (!found) throw new Error(`Not laid out: ${locator}`);
  return found;
}

/** How far the list is from its end, in px. */
const fromEnd = (page: Page) =>
  view(page).evaluate((node) => node.scrollHeight - node.clientHeight - node.scrollTop);

/** Scroll the list with the wheel, over its rows. */
async function wheel(page: Page, by: number) {
  const { x, y, width, height } = await box(view(page));
  await page.mouse.move(x + width / 2, y + height / 2);
  await page.mouse.wheel(0, by);
}

/** Scroll up from the list's end, until the scroll has come to rest. */
async function leaveEnd(page: Page) {
  await wheel(page, -500);
  await expect.poll(() => fromEnd(page)).toBeGreaterThanOrEqual(498);
}

async function openTrajectory(page: Page, path = '/source') {
  await page.goto(path);
  await page
    .getByRole('navigation', { name: 'Run views' })
    .getByRole('button', { name: 'trajectory' })
    .click();
  await expect(page.locator('[data-step-key]').first()).toBeAttached();
}

test.use({ viewport: { width: 1084, height: 685 } });

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await (await request.get('/__fixture/state')).json()).unknown).toEqual([]);
});

test.describe('while a run is live', () => {
  test.beforeEach(async ({ request }) => {
    await configure(request, { jobs: { source: running }, threadEvents: { source: history() } });
  });

  test('the list opens at its end and follows new steps there', async ({ page, request }) => {
    await openTrajectory(page);
    await expect(row(page, CALLS - 1)).toBeInViewport();
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);

    for (let index = CALLS; index < CALLS + 5; index += 1) await emit(request, call(index));
    await expect(row(page, CALLS + 4)).toBeInViewport();
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await expect(newSteps(page)).toHaveCount(0);
  });

  test('a reader who scrolled up keeps their place, and a button counts the new steps', async ({
    page,
    request,
  }) => {
    await openTrajectory(page);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await leaveEnd(page);
    await expect(newSteps(page)).toHaveCount(0);

    const held = row(page, 24);
    const before = await box(held);
    await emit(request, call(CALLS));
    await expect(newSteps(page)).toHaveText(/1 new step$/);
    await emit(request, [...call(CALLS + 1), ...call(CALLS + 2)]);
    await expect(newSteps(page)).toHaveText(/3 new steps$/);
    expect((await box(held)).y).toBeCloseTo(before.y, 0);

    // The button is clear of the composer, goes to the end, and following resumes.
    const composer = await box(page.locator('[data-composer-dock]'));
    const button = await box(newSteps(page));
    expect(button.y + button.height).toBeLessThan(composer.y);
    await newSteps(page).click();
    await expect(newSteps(page)).toHaveCount(0);
    expect(await fromEnd(page)).toBeLessThanOrEqual(2);
    await emit(request, call(CALLS + 3));
    await expect(row(page, CALLS + 3)).toBeInViewport();
  });

  test('scrolling back to the end follows again', async ({ page, request }) => {
    await openTrajectory(page);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await wheel(page, -400);
    await emit(request, call(CALLS));
    await expect(newSteps(page)).toBeVisible();

    await wheel(page, 2000);
    await expect(newSteps(page)).toHaveCount(0);
    await emit(request, call(CALLS + 1));
    await expect(row(page, CALLS + 1)).toBeInViewport();
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
  });

  test('a step opened from a link stays on screen while steps arrive', async ({
    page,
    request,
  }) => {
    await page.goto('/source#run-1/step-tool:1:c10');
    await expect(row(page, 10)).toHaveAttribute('aria-current', 'true');
    await expect(row(page, 10)).toBeInViewport();
    const before = await box(row(page, 10));

    await emit(request, [...call(CALLS), ...call(CALLS + 1)]);
    await expect(newSteps(page)).toHaveText(/2 new steps$/);
    expect((await box(row(page, 10))).y).toBeCloseTo(before.y, 0);
  });

  for (const state of ['running', 'succeeded']) {
    test(`new steps are counted through a reload that finds the run ${state}`, async ({
      page,
      request,
    }) => {
      await openTrajectory(page);
      await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
      await leaveEnd(page);
      await emit(request, [...call(CALLS), ...call(CALLS + 1)]);
      await expect(newSteps(page)).toHaveText(/2 new steps$/);
      const before = await box(row(page, 24));

      // The page reads the conversation again, which has a step its stream never sent.
      const events = [...history(), ...call(CALLS), ...call(CALLS + 1), ...call(CALLS + 2)];
      const conversation_state = state === 'running' ? 'running' : 'idle';
      await configure(request, {
        jobs: { source: { state, conversation_state } },
        threadEvents: { source: events },
      });
      await page.route('**/jobs/source/artifacts/images**', (route) =>
        route.fulfill({ json: { images: [], truncated: false } }),
      );
      // Id 0: the frame is not a stored event, and the read leaves it out.
      await emit(request, [
        { id: 0, event_type: 'job_finished', state: 'succeeded', published_pr_url: null },
      ]);
      await expect(row(page, CALLS + 2)).toBeAttached();
      await expect(newSteps(page)).toHaveText(/3 new steps$/);
      expect((await box(row(page, 24))).y).toBeCloseTo(before.y, 0);
    });
  }

  test.describe('with a subagent', () => {
    test.beforeEach(async ({ request }) => {
      const spawn = { description: 'Read the parser', prompt: 'Read it' };
      const read = { file_path: 'parser.py' };
      const events = [
        stored(90, 'tool_use', { id: 'agent', name: 'Agent', input: spawn }),
        stored(91, 'tool_use', {
          id: 'read',
          name: 'Read',
          input: read,
          parent_tool_use_id: 'agent',
        }),
        stored(92, 'tool_result', {
          tool_use_id: 'read',
          content: 'ok',
          parent_tool_use_id: 'agent',
        }),
        stored(93, 'tool_result', { tool_use_id: 'agent', content: 'ok' }),
      ];
      const source = [...history().slice(0, 2), ...events, ...history().slice(2)];
      await configure(request, { threadEvents: { source } });
    });

    /** List the steps of the agent named `option`. */
    async function choose(page: Page, option: string | RegExp) {
      await page.getByRole('combobox', { name: 'Show steps from' }).click();
      await page.getByRole('option', { name: option }).click();
    }

    test('choosing it and then all agents makes no step new', async ({ page, request }) => {
      await openTrajectory(page);
      await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
      await leaveEnd(page);
      await choose(page, /Read the parser/);
      await expect(row(page, 24)).toHaveCount(0);

      await choose(page, 'All agents');
      await expect(row(page, CALLS - 1)).toBeAttached();
      await expect(newSteps(page)).toHaveCount(0);
      // The shorter list took the view to its end, and that is no scroll of the reader's.
      expect(await fromEnd(page)).toBeGreaterThan(100);
      await emit(request, call(CALLS));
      await expect(newSteps(page)).toHaveText(/1 new step$/);
      expect(await fromEnd(page)).toBeGreaterThan(100);
    });

    test('the steps others took while it was read are new in all agents’ list', async ({
      page,
      request,
    }) => {
      await openTrajectory(page);
      await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
      await leaveEnd(page);
      await choose(page, /Read the parser/);
      await expect(row(page, 24)).toHaveCount(0);
      for (let index = CALLS; index < CALLS + 10; index += 1) await emit(request, call(index));
      // The page has the steps, which this list leaves out: 42 calls, and these ten.
      await expect(page.getByRole('button', { name: /52 tool calls$/ })).toBeVisible();
      await expect(newSteps(page)).toHaveCount(0);

      await choose(page, 'All agents');
      await expect(newSteps(page)).toHaveText(/10 new steps$/);
    });

    test('its list leaves the run’s status to the line above the composer', async ({ page }) => {
      await openTrajectory(page);
      const status = page.getByRole('status', { name: 'Agent status' });
      await expect(page.locator('[data-live-row]')).toHaveCount(1);
      await choose(page, /Read the parser/);
      await expect(page.locator('[data-live-row]')).toHaveCount(0);
      await expect(page.locator('[data-composer-dock]').locator(status)).toHaveText('Thinking…');
      await expect(status).toHaveCount(1);
    });
  });

  test('a search without a match keeps the place, and following', async ({ page, request }) => {
    await openTrajectory(page);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    const search = page.getByRole('searchbox', { name: 'Search steps' });
    await search.fill('zzz');
    await expect(page.locator('[data-step-key]')).toHaveCount(0);
    await search.fill('');
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await emit(request, call(CALLS));
    await expect(row(page, CALLS)).toBeInViewport();

    await leaveEnd(page);
    const before = await box(row(page, 26));
    await search.fill('zzz');
    await expect(page.locator('[data-step-key]')).toHaveCount(0);
    await search.fill('');
    await expect(row(page, 26)).toBeInViewport();
    expect((await box(row(page, 26))).y).toBeCloseTo(before.y, 0);
  });

  test('a filter whose list fits the window leaves the steps it hides new', async ({
    page,
    request,
  }) => {
    await openTrajectory(page);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await leaveEnd(page);
    await emit(request, [...call(CALLS), ...call(CALLS + 1)]);
    await expect(newSteps(page)).toHaveText(/2 new steps$/);

    await chip(page, /^Errors 2$/).click();
    await expect(page.locator('[data-step-key]')).toHaveCount(6);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await expect(newSteps(page)).toHaveCount(0);
    await chip(page, /^Errors 2$/).click();
    await expect(newSteps(page)).toHaveText(/2 new steps$/);
  });

  test('a streamed answer that completes keeps the count of new steps', async ({
    page,
    request,
  }) => {
    const piece = (id: number, text: string) =>
      stored(id, 'message', { text, preview_id: 'p1', stream_state: 'delta' });
    await configure(request, { threadEvents: { source: [...history(), piece(300, 'Part')] } });
    await openTrajectory(page);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await leaveEnd(page);

    await emit(request, call(CALLS + 101));
    await expect(newSteps(page)).toHaveText(/1 new step$/);
    await emit(request, [
      stored(400, 'message', { text: 'Part of it.', preview_id: 'p1', usage_id: 'm1' }),
      ...call(CALLS + 121),
    ]);
    await expect(newSteps(page)).toHaveText(/2 new steps$/);
  });

  test('the step in progress is the last row, with its time, and is said once', async ({
    page,
    request,
  }) => {
    await openTrajectory(page);
    const status = page.getByRole('status', { name: 'Agent status' });
    // Between calls the agent thinks: a row of its own ends the list.
    await expect(status).toHaveText('Thinking…');
    await expect(page.locator('[data-live-row="own"]')).toBeInViewport();
    await expect(page.locator('[data-composer-dock]').getByText('Thinking…')).toHaveCount(0);

    await emit(request, [
      stored(900, 'tool_use', { id: 'build', name: 'Bash', input: { command: COMMAND } }, 12),
    ]);
    const running = page.locator('[data-step-key="tool:source:1:build"]');
    await expect(running).toBeInViewport();
    await expect(running).toHaveText(/npm run build.*1\ds$/);
    await expect(status).toHaveText(`Running ${COMMAND}`);
    // Its own row shows it, so the line for screen readers takes no room.
    expect((await box(page.locator('[data-live-row="step"]'))).height).toBeLessThanOrEqual(1);
    await expect(page.getByText(COMMAND)).toHaveCount(2);
  });
});

test.describe('with a filter on', () => {
  test.beforeEach(async ({ request }) => {
    await configure(request, { threadEvents: { source: history() } });
  });

  test('each match keeps a dimmed row on either side, and the counts are of matches', async ({
    page,
  }) => {
    await openTrajectory(page);
    await chip(page, /^Errors 2$/).click();

    await expect(page.locator('[data-step-key]')).toHaveCount(6);
    await expect(page.locator('[data-context-row]')).toHaveCount(4);
    await expect(page.getByText(/^2 of \d+$/)).toBeVisible();
    await expect(row(page, 19)).toHaveAccessibleName(/^Context, not a match: /);
    await expect(row(page, 19)).toHaveCSS('opacity', '0.6');
    await expect(row(page, 20)).toHaveCSS('opacity', '1');

    // The keys go from match to match.
    await page.keyboard.press('j');
    await page.keyboard.press('j');
    await expect(row(page, 30)).toHaveAttribute('aria-current', 'true');
  });

  test('clearing it keeps the selected row where it was', async ({ page }) => {
    await openTrajectory(page);
    await chip(page, /^Errors 2$/).click();
    await row(page, 30).click();
    await expect(row(page, 30)).toHaveAttribute('aria-current', 'true');
    const before = await box(row(page, 30));

    await chip(page, /^Errors 2$/).click();
    await expect(page.locator('[data-context-row]')).toHaveCount(0);
    expect((await box(row(page, 30))).y).toBeCloseTo(before.y, 0);
  });

  test('clearing the search with nothing selected keeps the row at the top', async ({ page }) => {
    await openTrajectory(page);
    const search = page.getByRole('searchbox', { name: 'Search steps' });
    await search.fill('part 2');
    await expect(row(page, 0)).toHaveCount(0);
    await expect(row(page, 2)).toBeVisible();
    await search.fill('part 20');
    await expect(page.locator('[data-step-key]')).toHaveCount(3);
    const before = await box(row(page, 19));

    await search.fill('');
    await expect(row(page, 0)).toBeAttached();
    expect((await box(row(page, 19))).y).toBeCloseTo(before.y, 0);
  });
});

/** What a reader may do before the inherited steps are there, without scrolling the list. */
const BEFORE_INHERITED: [string, (page: Page) => Promise<void>][] = [
  ['', async () => {}],
  [
    ', after a wheel turn that scrolls nothing',
    async (page) => {
      await wheel(page, -200);
    },
  ],
  [
    ', after a search that was cleared',
    async (page) => {
      const search = page.getByRole('searchbox', { name: 'Search steps' });
      await search.fill('zzz');
      await expect(page.locator('[data-step-key]')).toHaveCount(0);
      await search.fill('');
      await expect(page.locator('[data-step-key]').first()).toBeInViewport();
    },
  ],
];
for (const [when, act] of BEFORE_INHERITED) {
  test(`a fork opens at its first inherited step, which is read after its own${when}`, async ({
    page,
    request,
  }) => {
    // A fork of the conversation's turn, and the turn that then ran in the fork.
    await request.post('/api/v1/agent/jobs/source/fork', { data: {} });
    const own = history().map((event) => ({
      ...event,
      id: event.id + 1000,
      job_id: 'own',
      turn_no: 2,
    }));
    await configure(request, {
      jobs: { own: { thread_id: 'thread-fork-1', parent_job_id: 'fork-1', turn_no: 2 } },
      threadEvents: { source: history(), own },
    });
    // The source's events answer late, once the fork's own steps are on screen.
    let release = () => {};
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route('**/jobs/source/thread/events*', async (route) => {
      await held;
      await route.continue();
    });
    await openTrajectory(page, '/own');
    await expect(page.locator('[data-step-key^="tool:own:"]')).toHaveCount(CALLS);
    expect(await view(page).evaluate((node) => node.scrollTop)).toBe(0);
    const inherited = page.locator('[data-step-key^="tool:source:"]');
    await expect(inherited).toHaveCount(0);

    await act(page);
    expect(await view(page).evaluate((node) => node.scrollTop)).toBe(0);

    release();
    await expect(inherited).toHaveCount(CALLS);
    await expect(inherited.first()).toBeInViewport();
    expect(await view(page).evaluate((node) => node.scrollTop)).toBe(0);
    await expect(newSteps(page)).toHaveCount(0);
  });
}

test('the open overview takes at most 160px and leaves the list most of the room', async ({
  page,
  request,
}) => {
  await page.addInitScript(() => localStorage.setItem('agents.trajectory.overview.expanded', '1'));
  await configure(request, { threadEvents: { source: history() } });
  await openTrajectory(page);

  const header = page.getByTestId('trajectory-overview-toolbar');
  const listHeight = async () => {
    const { y, height } = await box(header);
    return (await box(page.locator('[data-composer-dock]'))).y - y - height;
  };
  expect((await box(header)).height).toBeLessThanOrEqual(160 + 48);
  expect(await listHeight()).toBeGreaterThan(200);

  // Folded, the strip and the one row of controls leave more than half the window.
  await page.getByRole('button', { name: 'Execution overview', expanded: true }).click();
  await expect.poll(listHeight).toBeGreaterThan(685 / 2);
});
