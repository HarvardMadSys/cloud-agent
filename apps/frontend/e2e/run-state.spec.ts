import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Where a run stands, as the task header, the transcript and the sidebar say
// it in a browser: one state for all of them, from the sandbox being set up to
// the run's end. The agent's closing record leaves the run finishing until the
// job's own stream says it ended; only then does any of them say it is done.

/** One of the turn's stored events, recorded `secondsAgo` before now. */
function event(id: number, event_type: string, payload: Record<string, unknown>, secondsAgo = 0) {
  return {
    id,
    attempt_id: 1,
    seq: id,
    event_type,
    payload,
    created_at: new Date(Date.now() - secondsAgo * 1000).toISOString(),
    job_id: 'source',
    turn_no: 1,
  };
}

const ago = (seconds: number) => new Date(Date.now() - seconds * 1000).toISOString();

/** The fixture's job runs, started `seconds` ago, with these records so far. */
async function run(
  request: APIRequestContext,
  events: unknown[],
  seconds = 60,
  fields: Record<string, unknown> = {},
) {
  const config = {
    jobs: {
      source: {
        state: 'running',
        conversation_state: 'running',
        current_attempt_id: 1,
        started_at: ago(seconds),
        ...fields,
      },
    },
    threadEvents: { source: events },
  };
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
}

async function emit(request: APIRequestContext, events: unknown[]) {
  const response = await request.post('/__fixture/emit', { data: { job: 'source', events } });
  expect(response.ok()).toBe(true);
  expect((await response.json()).streams).toBeGreaterThan(0);
}

async function box(locator: Locator) {
  const found = await locator.boundingBox();
  if (!found) throw new Error(`Not laid out: ${locator}`);
  return found;
}

const pill = (page: Page) => page.getByRole('group', { name: 'Run status', exact: true });
const transcript = (page: Page) => page.getByRole('region', { name: 'Task progress' });
const sidebarIcon = (page: Page) =>
  page
    .locator('#agents-sidebar')
    .getByRole('link', { name: 'Source conversation', exact: true })
    .getByRole('img');

// These rows are Standard's: Compact, the level of an account that has chosen
// none, folds a finished run's process rows. The browser holds Standard as the
// account's choice, under the key of `transcriptPresentationDefaultKey` for the
// fixture's user (`/v1/session/me` in service.mjs).
const STANDARD_ACTIVITY = ['agents.transcript.presentation.default:browser-owner', 'standard'];

test.beforeEach(async ({ request, page }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await page.addInitScript(([key, level]) => localStorage.setItem(key, level), STANDARD_ACTIVITY);
});
test.afterEach(async ({ request }) => {
  expect((await (await request.get('/__fixture/state')).json()).unknown).toEqual([]);
});

test.describe('in a 1084px window', () => {
  test.use({ viewport: { width: 1084, height: 685 } });

  test('before the agent’s first record, the pill and the transcript say the sandbox is set up', async ({
    page,
    request,
  }) => {
    await run(request, [event(1, 'lifecycle', { phase: 'started' }, 5)], 5);
    await page.goto('/source');
    await expect(pill(page)).toHaveText(/^Setting up·\d+s$/);
    // The setup row says it once; no second line repeats it.
    await expect(transcript(page).getByText(/^Setting up sandbox…/)).toHaveCount(1);
    await expect(page.getByText('In progress', { exact: true })).toHaveCount(0);
    await expect(page.getByRole('button', { name: /^Stop/ })).toBeVisible();
  });

  test('from the sandbox being ready to the first output, the pill and the transcript name each step', async ({
    page,
    request,
  }) => {
    const claude = { runtime: 'claude-code' };
    await run(
      request,
      [
        event(1, 'lifecycle', { phase: 'started', resident_state: 'stopped' }, 12),
        event(2, 'lifecycle', { phase: 'workspace_ready' }, 8),
      ],
      12,
      claude,
    );
    await page.goto('/source');
    const status = page.getByRole('status', { name: 'Agent status' });
    const elapsed = page.getByRole('timer', { name: 'Elapsed activity time' });
    const seconds = async () => Number.parseInt((await elapsed.textContent()) ?? '', 10);
    await expect(transcript(page).getByText('Sandbox ready')).toBeVisible();
    await expect(status).toHaveText('Starting Claude Code…');
    await expect(pill(page)).toHaveText(/^Starting agent·\d+s$/);
    await expect(sidebarIcon(page)).toHaveAccessibleName(/^Running/);
    // Timed from the sandbox being ready, 8 seconds ago.
    expect(await seconds()).toBeGreaterThanOrEqual(8);

    // The host handed the prompt over; Claude Code has not said it is up.
    await emit(request, [event(3, 'lifecycle', { phase: 'turn_started' })]);
    await expect(transcript(page).getByText('Sandbox ready')).toBeVisible();
    await expect(status).toHaveText('Starting Claude Code…');

    await emit(request, [event(4, 'lifecycle', { phase: 'init' })]);
    await expect(status).toHaveText('Waiting for the first response…');
    await expect(pill(page)).toHaveText(/^Awaiting reply·\d+s$/);
    expect(await seconds()).toBeLessThan(8);

    await emit(request, [event(5, 'message', { text: 'I will list the files.' })]);
    await expect(transcript(page).getByText('I will list the files.')).toBeVisible();
    await expect(status).toHaveText('Thinking…');
    await expect(pill(page)).toHaveText(/^Thinking·/);
  });

  test('the run is finishing everywhere until its stream says it ended, then done everywhere', async ({
    page,
    request,
  }) => {
    await run(request, [
      event(1, 'lifecycle', { phase: 'started' }, 60),
      event(2, 'lifecycle', { phase: 'workspace_ready' }, 58),
      event(3, 'lifecycle', { phase: 'turn_started' }, 57),
      event(4, 'message', { text: 'I will list the files.' }, 40),
    ]);
    await page.goto('/source');
    await expect(pill(page)).toHaveText(/^Thinking·1m \d+s$/);
    await expect(sidebarIcon(page)).toHaveAccessibleName(/^Running/);

    // The agent ends its turn; the platform still saves the workspace.
    await emit(request, [
      event(5, 'message', { text: 'The workspace has two files.' }),
      event(6, 'lifecycle', { phase: 'result' }),
    ]);
    await expect(transcript(page).getByText('The workspace has two files.')).toBeVisible();
    await expect(pill(page)).toHaveText(/^Finishing·/);
    await expect(page.getByRole('status', { name: 'Agent status' })).toHaveText('Finishing…');
    await expect(page.getByText('Agent finished', { exact: true })).toHaveCount(0);
    await expect(page.getByText('In progress', { exact: true })).toHaveCount(0);
    await expect(page.getByRole('button', { name: /^Stop/ })).toBeVisible();
    await expect(sidebarIcon(page)).toHaveAccessibleName(/^Running/);

    // The job ends, and its stream says so: the page reads the row again, and
    // looks for the turn's screenshots, of which there are none.
    await page.route('**/api/v1/agent/jobs/source/artifacts/images**', (route) =>
      route.fulfill({ json: { images: [], truncated: false } }),
    );
    const config = {
      jobs: {
        source: { state: 'succeeded', conversation_state: 'idle', finished_at: ago(0) },
      },
    };
    expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
    await emit(request, [
      { id: 7, event_type: 'job_finished', state: 'succeeded', published_pr_url: null },
    ]);
    await expect(pill(page)).toHaveText(/^Done·1m \d+s$/);
    await expect(transcript(page).getByText('Agent finished', { exact: true })).toBeVisible();
    await expect(page.getByRole('status', { name: 'Agent status' })).toHaveCount(0);
    await expect(page.getByRole('button', { name: /^Stop/ })).toHaveCount(0);
    // The sidebar's list has not read the end yet; the open conversation's row
    // follows the page.
    await expect(sidebarIcon(page)).toHaveAccessibleName(/^Done/);
  });
});

// The pill's longest words keep its fixed width where the title can wrap, so
// the header stays still as a run starts.
test('the pill keeps its width while a run starts in an 884px window', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 884, height: 685 });
  await run(request, [event(1, 'lifecycle', { phase: 'started' }, 75)], 75);
  await page.goto('/source');
  await expect(pill(page)).toHaveText(/^Setting up·1m \d+s$/);
  const { width } = await box(pill(page));
  await emit(request, [event(2, 'lifecycle', { phase: 'workspace_ready' })]);
  await expect(pill(page)).toHaveText(/^Starting agent·1m \d+s$/);
  expect((await box(pill(page))).width).toBe(width);
  await emit(request, [event(3, 'lifecycle', { phase: 'turn_started' })]);
  await expect(pill(page)).toHaveText(/^Awaiting reply·1m \d+s$/);
  expect((await box(pill(page))).width).toBe(width);
});

// The widths the layout specs use, and a 320px phone. The pill sits in the
// title row, beside the title and the task menu, and leaves the controls' row
// as it was. Below 390px that row has no room for Stop and wraps once a run
// starts, as it did before the pill.
for (const width of [1440, 1084, 884, 404, 320]) {
  test(`the status pill fits the header beside the title at ${width}px`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width, height: 685 });
    await page.goto('/source');
    await expect(pill(page)).toHaveText('Done');
    const header = page.locator('header.agent-conversation-header');
    const titleRow = page.locator('.agent-conversation-context');
    const idle = await box(header);
    const idleTitleRow = await box(titleRow);

    await run(request, [
      event(1, 'lifecycle', { phase: 'started' }, 60),
      event(2, 'lifecycle', { phase: 'workspace_ready' }, 58),
      event(3, 'tool_use', { id: 'call_1', name: 'commandExecution', input: 'npm test' }, 12),
    ]);
    await page.goto('/source');
    await expect(pill(page)).toHaveText(/^Running tool·1m \d+s$/);
    const shown = await box(pill(page));
    const bounds = await box(header);
    expect(shown.x).toBeGreaterThanOrEqual(bounds.x);
    expect(shown.x + shown.width).toBeLessThanOrEqual(bounds.x + bounds.width + 0.5);
    // Beside the title and the repository under it, which keep some of their width,
    // and above the views' row.
    const title = await box(page.locator('.agent-conversation-title'));
    const middle = shown.y + shown.height / 2;
    expect(middle).toBeGreaterThan(title.y);
    expect(middle).toBeLessThan(title.y + title.height);
    expect(title.width).toBeGreaterThan(40);
    expect(shown.x).toBeGreaterThanOrEqual(title.x + title.width);
    const views = await box(page.getByRole('navigation', { name: 'Run views' }));
    if (views.y > title.y + title.height) expect(shown.y + shown.height).toBeLessThan(views.y);
    // The task menu stays whole on the same row, and nothing runs off the page.
    const menu = await box(page.getByRole('button', { name: 'Task actions', exact: true }));
    expect(menu.x).toBeGreaterThanOrEqual(shown.x + shown.width);
    expect(menu.x + menu.width).toBeLessThanOrEqual(width);
    expect(Math.abs(menu.y + menu.height / 2 - middle)).toBeLessThan(4);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    // The title row keeps its height whatever the pill says.
    expect((await box(titleRow)).height).toBeLessThanOrEqual(idleTitleRow.height + 0.5);
    // No taller than the header of the same conversation once its run has ended,
    // where the controls' row holds Stop.
    if (width >= 390) expect(bounds.height).toBeLessThanOrEqual(idle.height + 0.5);
  });
}

// A turn that ended because its agent was not signed in to its owner's plan
// waits for that sign-in, which its card offers. The pill says so in the
// sidebar's words and amber, and leaves the header as any ended run does.
const SIGN_IN_DETAIL =
  'Codex is not signed in to ChatGPT in this chat. Open this chat’s Terminal tab, choose ' +
  'Sign in to ChatGPT, finish signing in there, and send your message again. ' +
  '(subscription_sign_in_required)';

// A run of hours: in English the state is wider than the pill's fixed width
// with such a time, and the pill grows for it.
for (const { width, seconds, clock } of [
  { width: 1084, seconds: 5, clock: '5s' },
  { width: 404, seconds: 5, clock: '5s' },
  { width: 1084, seconds: 23 * 3600 + 59 * 60, clock: '23h 59m' },
]) {
  test(`a run of ${clock} waiting for its owner’s sign-in reads alike in the pill and the sidebar at ${width}px`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width, height: 685 });
    await page.route('**/api/v1/agent/config', async (route) => {
      const config = await (await route.fetch()).json();
      const plan = {
        id: 'sub_codex',
        name: 'ChatGPT',
        agent: 'Codex',
        models: ['gpt-5.5'],
        model_runtimes: { 'gpt-5.5': ['codex'] },
        model_efforts: {},
      };
      await route.fulfill({ json: { ...config, subscription_sources: [plan] } });
    });
    const source = {
      state: 'failed',
      conversation_state: 'failed',
      model: 'gpt-5.5',
      model_connection_id: 'sub_codex',
      started_at: ago(65 + seconds),
      finished_at: ago(65),
      detail: SIGN_IN_DETAIL,
    };
    const config = { jobs: { source } };
    expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
    // The page looks for the turn's screenshots, of which there are none.
    await page.route('**/api/v1/agent/jobs/source/artifacts/images**', (route) =>
      route.fulfill({ json: { images: [], truncated: false } }),
    );
    await page.goto('/source');

    await expect(page.getByRole('button', { name: 'Sign in to ChatGPT' })).toBeVisible();
    await expect(pill(page)).toHaveText(`Waiting for sign-in·${clock}`);
    await expect(pill(page)).toHaveAttribute('title', `Waiting for sign-in · ${clock}`);
    // The pill holds its words, growing past its fixed width where it must.
    const { inside, drawn, fixed } = await pill(page).evaluate((element) => ({
      inside: element.scrollWidth,
      drawn: element.clientWidth,
      fixed: parseFloat(getComputedStyle(element).minWidth),
    }));
    expect(inside).toBeLessThanOrEqual(drawn);
    if (seconds > 3600) expect(drawn).toBeGreaterThan(fixed);
    await expect(page.getByRole('button', { name: /^Stop/ })).toHaveCount(0);
    if (width >= 1084) {
      await expect(sidebarIcon(page)).toHaveAccessibleName(/^Waiting for sign-in/);
      const dot = pill(page).locator('span').first();
      const glyph = sidebarIcon(page).locator('svg');
      const colour = await glyph.evaluate((svg) => getComputedStyle(svg).color);
      expect(await dot.evaluate((span) => getComputedStyle(span).backgroundColor)).toBe(colour);
    }

    // The pill, the title and the task menu share the title row, on the page.
    const shown = await box(pill(page));
    const title = await box(page.locator('.agent-conversation-title'));
    const middle = shown.y + shown.height / 2;
    expect(middle).toBeGreaterThan(title.y);
    expect(middle).toBeLessThan(title.y + title.height);
    expect(title.width).toBeGreaterThan(40);
    const menu = await box(page.getByRole('button', { name: 'Task actions', exact: true }));
    expect(menu.x).toBeGreaterThanOrEqual(shown.x + shown.width);
    expect(menu.x + menu.width).toBeLessThanOrEqual(width);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
  });
}
