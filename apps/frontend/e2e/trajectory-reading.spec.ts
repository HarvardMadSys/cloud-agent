import { type Page, type Route } from '@playwright/test';
import {
  box,
  configure,
  emit,
  emitRecords,
  fromEnd,
  newSteps,
  noUnknownCalls,
  openView,
  view,
} from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';
import { answer, at, attempt, call, ends, opens, setUp, tells, text } from './turns';

const COMMAND = 'npm run build';

const command = (index: number, fields: Parameters<typeof call>[3] = {}) =>
  call('Bash', { command: `part ${index}` }, 'ok', fields);

const CALLS = 40;
const PREPARED = setUp(300);
const COMMANDS = Array.from({ length: CALLS }, (_, index) =>
  command(index, {
    state: index === 20 || index === 30 ? 'failed' : 'done',
    ...at(280 - index * 5, 0),
  }),
);
const HISTORY = [...PREPARED, ...COMMANDS];
/** The number of the span of the command at `index`, where only commands follow the history. */
const no = (index: number) => PREPARED.length + 1 + index;
const tellsCommand = (index: number) => tells(no(index), command(index));

const running = {
  state: 'running',
  conversation_state: 'running',
  current_attempt_id: 1,
  started_at: new Date(Date.now() - 300_000).toISOString(),
};

/** A conversation with a subagent, whose `reads` calls stand before the commands. */
function withSubagent(reads: number) {
  const agent = PREPARED.length + 1;
  const spawn = { description: 'Read the parser', prompt: 'Read it' };
  const subagent = Array.from({ length: reads }, (_, index) =>
    call('Read', { file_path: index === 0 ? 'parser.py' : `file${index}.py` }, 'ok', {
      parent: agent,
      agent,
      ...at(288, 1),
    }),
  );
  return attempt([...PREPARED, call('Agent', spawn, 'ok', at(290, 4)), ...subagent, ...COMMANDS]);
}

async function choose(page: Page, option: string | RegExp) {
  await page.getByRole('combobox', { name: 'Show steps from' }).click();
  await page.getByRole('option', { name: option }).click();
}

const row = (page: Page, index: number) =>
  page.locator('[data-step-key]').filter({ hasText: new RegExp(`part ${index}(?!\\d)`) });
const chip = (page: Page, name: RegExp) =>
  page.getByRole('group', { name: 'Show only' }).getByRole('button', { name });

async function wheel(page: Page, by: number) {
  const { x, y, width, height } = await box(view(page));
  await page.mouse.move(x + width / 2, y + height / 2);
  await page.mouse.wheel(0, by);
}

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

test.afterEach(noUnknownCalls);

test.describe('while a run is live', () => {
  test.beforeEach(async ({ request }) => {
    await configure(request, { jobs: { source: running }, attempts: [attempt(HISTORY)] });
  });

  test('the list opens at its end and follows new steps there', async ({ page, request }) => {
    await openTrajectory(page);
    await expect(row(page, CALLS - 1)).toBeInViewport();
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);

    for (let index = CALLS; index < CALLS + 5; index += 1)
      await emitRecords(request, [tellsCommand(index)]);
    await expect(row(page, CALLS + 4)).toBeInViewport();
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await expect(newSteps(page)).toHaveCount(0);
  });

  // Those rules look along siblings: around the rows, they have the browser work out the style of
  // every row again with each new step.
  test('no `space-*` or `divide-*` stands around the rows', async ({ page }) => {
    await openTrajectory(page);
    await expect(row(page, CALLS - 1)).toBeAttached();
    await expect(
      page.locator(
        ':is([class*="space-y-"], [class*="space-x-"], [class*="divide-"]) [data-step-key]',
      ),
    ).toHaveCount(0);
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
    await emitRecords(request, [tellsCommand(CALLS)]);
    await expect(newSteps(page)).toHaveText(/1 new step$/);
    await emitRecords(request, [tellsCommand(CALLS + 1), tellsCommand(CALLS + 2)]);
    await expect(newSteps(page)).toHaveText(/3 new steps$/);
    expect((await box(held)).y).toBeCloseTo(before.y, 0);

    const composer = await box(page.locator('[data-composer-dock]'));
    const button = await box(newSteps(page));
    expect(button.y + button.height).toBeLessThan(composer.y);
    await newSteps(page).click();
    await expect(newSteps(page)).toHaveCount(0);
    expect(await fromEnd(page)).toBeLessThanOrEqual(2);
    await emitRecords(request, [tellsCommand(CALLS + 3)]);
    await expect(row(page, CALLS + 3)).toBeInViewport();
  });

  test('scrolling back to the end follows again', async ({ page, request }) => {
    await openTrajectory(page);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await wheel(page, -400);
    await emitRecords(request, [tellsCommand(CALLS)]);
    await expect(newSteps(page)).toBeVisible();

    await wheel(page, 2000);
    await expect(newSteps(page)).toHaveCount(0);
    await emitRecords(request, [tellsCommand(CALLS + 1)]);
    await expect(row(page, CALLS + 1)).toBeInViewport();
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
  });

  test('a step opened from a link stays on screen while steps arrive', async ({
    page,
    request,
  }) => {
    await page.goto(`/source#run-1/step-1:${no(10)}`);
    await expect(row(page, 10)).toHaveAttribute('aria-current', 'true');
    await expect(row(page, 10)).toBeInViewport();
    const before = await box(row(page, 10));

    await emitRecords(request, [tellsCommand(CALLS), tellsCommand(CALLS + 1)]);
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
      await emitRecords(request, [tellsCommand(CALLS), tellsCommand(CALLS + 1)]);
      await expect(newSteps(page)).toHaveText(/2 new steps$/);
      const before = await box(row(page, 24));

      // Only a read of the turn has the third: the stream did not tell of it.
      const more = [CALLS, CALLS + 1, CALLS + 2].map((index) => command(index));
      const conversation_state = state === 'running' ? 'running' : 'idle';
      await configure(request, {
        jobs: { source: { state, conversation_state } },
        attempts: [attempt([...HISTORY, ...more])],
      });
      await page.route('**/jobs/source/artifacts/images**', (route) =>
        route.fulfill({ json: { images: [], truncated: false } }),
      );
      if (state === 'running') {
        // One that breaks off and is refused has the page read the turn.
        const refuse = (route: Route) => route.fulfill({ status: 503, json: {} });
        await page.route('**/jobs/source/trajectory/stream*', refuse, { times: 1 });
        await emit(request, { job: 'source', drop: true });
      }
      await expect(row(page, CALLS + 2)).toBeAttached();
      await expect(newSteps(page)).toHaveText(/3 new steps$/);
      expect((await box(row(page, 24))).y).toBeCloseTo(before.y, 0);
    });
  }

  test.describe('with a subagent', () => {
    test.beforeEach(async ({ request }) => {
      await configure(request, { attempts: [withSubagent(1)] });
    });
    /** Two later than without the subagent. */
    const tellsCommand = (index: number) => tells(no(index) + 2, command(index));

    test('choosing it and then all agents makes no step new', async ({ page, request }) => {
      await openTrajectory(page);
      await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
      await leaveEnd(page);
      await choose(page, /Read the parser/);
      await expect(row(page, 24)).toHaveCount(0);

      await choose(page, 'All agents');
      await expect(row(page, CALLS - 1)).toBeAttached();
      await expect(newSteps(page)).toHaveCount(0);
      // The shorter list took the view to its end, which is no scroll of the reader's.
      expect(await fromEnd(page)).toBeGreaterThan(100);
      await emitRecords(request, [tellsCommand(CALLS)]);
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
      for (let index = CALLS; index < CALLS + 10; index += 1)
        await emitRecords(request, [tellsCommand(index)]);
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

  test('the list stays at its end as an agent, a search or a filter is chosen', async ({
    page,
    request,
  }) => {
    await configure(request, { attempts: [withSubagent(30)] });
    // Safari lays the page out while React takes rows out, and moves the list to what is left.
    await page.addInitScript(() => {
      const { removeChild } = Node.prototype;
      Node.prototype.removeChild = function remove<T extends Node>(child: T) {
        const removed = removeChild.call(this, child) as T;
        void document.querySelector('[aria-label="Task progress"]')?.scrollHeight;
        return removed;
      };
    });
    await openTrajectory(page);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);

    await choose(page, /Read the parser/);
    await expect(row(page, CALLS - 1)).toHaveCount(0);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await choose(page, 'All agents');
    await expect(row(page, CALLS - 1)).toBeAttached();
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await page.getByRole('searchbox', { name: 'Search steps' }).fill('part');
    await expect(page.getByText('parser.py')).toHaveCount(0);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await chip(page, /^Tools /).click();
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await emitRecords(request, [tells(no(CALLS) + 31, command(CALLS))]);
    await expect(row(page, CALLS)).toBeInViewport();
  });

  test('a search without a match keeps the place, and following', async ({ page, request }) => {
    await openTrajectory(page);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    const search = page.getByRole('searchbox', { name: 'Search steps' });
    await search.fill('zzz');
    await expect(page.locator('[data-step-key]')).toHaveCount(0);
    await search.fill('');
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await emitRecords(request, [tellsCommand(CALLS)]);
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
    await emitRecords(request, [tellsCommand(CALLS), tellsCommand(CALLS + 1)]);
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
    // An answer that is still being written after the commands of the one before it.
    const written = no(CALLS) + 1;
    const open = { state: 'open', ...at(1) } as const;
    await configure(request, {
      attempts: [attempt([...HISTORY, answer({}, open), text('Part', open)])],
    });
    await openTrajectory(page);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await leaveEnd(page);

    await emitRecords(request, [tells(written + 1, command(CALLS + 101))]);
    await expect(newSteps(page)).toHaveText(/1 new step$/);
    await emitRecords(request, [
      ends(written, { output: 'Part of it.' }),
      ends(written - 1),
      tells(written + 2, command(CALLS + 121)),
    ]);
    await expect(newSteps(page)).toHaveText(/2 new steps$/);
  });

  test('the step in progress is the last row, with its time, and is said once', async ({
    page,
    request,
  }) => {
    await openTrajectory(page);
    const status = page.getByRole('status', { name: 'Agent status' });
    await expect(status).toHaveText('Thinking…');
    await expect(page.locator('[data-live-row="own"]')).toBeInViewport();
    await expect(page.locator('[data-composer-dock]').getByText('Thinking…')).toHaveCount(0);

    await emitRecords(request, [
      opens(no(CALLS), call('Bash', { command: COMMAND }, null, at(12))),
    ]);
    const running = page.locator(`[data-step-key="1:${no(CALLS)}"]`);
    await expect(running).toBeInViewport();
    await expect(running).toHaveText(/npm run build.*1\ds$/);
    await expect(status).toHaveText(`Running ${COMMAND}`);
    expect((await box(page.locator('[data-live-row="step"]'))).height).toBeLessThanOrEqual(1);
    await expect(page.getByText(COMMAND)).toHaveCount(2);
  });
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 393, height: 852 }, hasTouch: true });

  test('a row stays where it is as its agent is chosen, and then all agents', async ({
    page,
    request,
  }) => {
    await configure(request, { attempts: [withSubagent(30)] });
    await page.goto('/source');
    await openView(page, 'trajectory');
    const list = page.getByRole('region', { name: 'trajectory', exact: true });
    const read = page.locator('[data-step-key]').filter({ hasText: 'file12.py' });
    const agents = page.getByRole('combobox', { name: 'Show steps from' });
    // The test's click on the picker may scroll the list too, so the reader's scroll comes after.
    await agents.click();
    await list.evaluate((node) => node.scrollTo(0, 272));
    const before = await box(read);
    await page.getByRole('option', { name: /Read the parser/ }).click();
    await expect(row(page, 0)).toHaveCount(0);
    await expect(read).toBeInViewport();
    expect((await box(read)).y).toBeCloseTo(before.y, 0);

    await agents.click();
    const then = await box(read);
    await page.getByRole('option', { name: 'All agents' }).click();
    await expect(row(page, 0)).toBeAttached();
    expect((await box(read)).y).toBeCloseTo(then.y, 0);
  });

  test('the row that is read stays under the header as the overview opens and closes', async ({
    page,
    request,
  }) => {
    await configure(request, { attempts: [withSubagent(30)] });
    await page.goto('/source');
    await openView(page, 'trajectory');
    const list = page.getByRole('region', { name: 'trajectory', exact: true });
    // The header grows once as the tab opens.
    await expect(page.getByRole('combobox', { name: 'Show steps from' })).toBeVisible();
    await settled(page.locator('body'));
    await list.evaluate((node) => node.scrollTo(0, 272));
    const header = page.locator('[data-trajectory-header]');
    const read = page.locator('[data-step-key]').filter({ hasText: 'file12.py' });
    const below = async () =>
      (await box(read)).y - (await box(header)).y - (await box(header)).height;
    const [before, closed] = [await below(), (await box(header)).height];
    const overview = header.getByRole('button', { name: /overview/i }).first();

    await overview.click();
    await expect.poll(async () => (await box(header)).height).toBeGreaterThan(closed + 100);
    await expect.poll(below).toBeCloseTo(before, 0);
    await overview.click();
    await expect.poll(async () => (await box(header)).height).toBeCloseTo(closed, 0);
    await expect.poll(below).toBeCloseTo(before, 0);
  });
});

test.describe('with a filter on', () => {
  test.beforeEach(async ({ request }) => {
    await configure(request, { attempts: [attempt(HISTORY)] });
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
    await request.post('/api/v1/agent/jobs/source/fork', { data: {} });
    await configure(request, {
      jobs: { own: { thread_id: 'thread-fork-1', parent_job_id: 'fork-1', turn_no: 2 } },
      attempts: [attempt(HISTORY), attempt(HISTORY, { attempt_id: 2, job_id: 'own', turn_no: 2 })],
    });
    let release = () => {};
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route('**/jobs/source/thread/trajectory*', async (route) => {
      await held;
      await route.continue();
    });
    const steps = (of: number) => page.locator(`[data-step-key^="${of}:"]`);
    await openTrajectory(page, '/own');
    await expect(steps(2)).toHaveCount(CALLS);
    expect(await view(page).evaluate((node) => node.scrollTop)).toBe(0);
    const inherited = steps(1);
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

test('the open overview takes at most 224px and leaves the list most of the room', async ({
  page,
  request,
}) => {
  await page.addInitScript(() => localStorage.setItem('agents.trajectory.overview.expanded', '1'));
  await configure(request, { attempts: [attempt(HISTORY)] });
  await openTrajectory(page);

  const header = page.getByTestId('trajectory-overview-toolbar');
  const listHeight = async () => {
    const { y, height } = await box(header);
    return (await box(page.locator('[data-composer-dock]'))).y - y - height;
  };
  expect((await box(header)).height).toBeLessThanOrEqual(224 + 48);
  expect(await listHeight()).toBeGreaterThan(200);

  await page.getByRole('button', { name: 'Execution overview', expanded: true }).click();
  await expect.poll(listHeight).toBeGreaterThan(685 / 2);
});
