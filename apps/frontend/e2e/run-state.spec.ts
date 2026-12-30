import { type APIRequestContext, type Page } from '@playwright/test';
import {
  ago,
  box,
  configure,
  emitRecords,
  noUnknownCalls,
  openView,
  pill,
  STANDARD_ACTIVITY,
  taskHeader,
} from './fixture';
import { expect, test } from './network-change';
import {
  at,
  attempt,
  call,
  ends,
  happened,
  setUp,
  tells,
  text,
  thinking,
  type Part,
} from './turns';

async function run(
  request: APIRequestContext,
  spans: Part[],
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
    attempts: [attempt(spans)],
  };
  await configure(request, config);
}

const transcript = (page: Page) => page.getByRole('region', { name: 'Task progress' });
const sidebarLink = (page: Page) =>
  page.locator('#agents-sidebar').getByRole('link', { name: 'Source conversation', exact: true });
const sidebarIcon = (page: Page) => sidebarLink(page).getByRole('img');

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await page.addInitScript(([key, level]) => localStorage.setItem(key, level), STANDARD_ACTIVITY);
});
test.afterEach(noUnknownCalls);

test.describe('in a 1084px window', () => {
  test.use({ viewport: { width: 1084, height: 685 } });

  test('before the agent’s first record, the pill and the transcript say the sandbox is set up', async ({
    page,
    request,
  }) => {
    await run(request, [happened('started', {}, at(5))], 5);
    await page.goto('/source');
    await expect(pill(page)).toHaveText(/^Setting up \d+s$/);
    // Seen once, in the setup's row; the region that reads it out draws nothing beside it.
    const row = transcript(page).locator('[data-block-key="source:e1:1"]');
    await expect(row).toHaveText(/^Setting up sandbox…/);
    const region = transcript(page).getByRole('status', { name: 'Agent status' });
    await expect(region).toHaveText('Setting up sandbox…');
    await expect(region.locator('xpath=ancestor::*[contains(@class, "sr-only")]')).toHaveCount(1);
    await expect(transcript(page).getByText(/^Setting up sandbox…/)).toHaveCount(2);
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
        happened('started', { resident_state: 'stopped' }, at(12)),
        happened('workspace_preparing', {}, at(12, 4)),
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
    await expect(pill(page)).toHaveText(/^Starting agent \d+s$/);
    await expect(sidebarIcon(page)).toHaveAccessibleName(/^Running/);
    expect(await seconds()).toBeGreaterThanOrEqual(8);

    await emitRecords(request, [tells(3, happened('turn_started'))]);
    await expect(transcript(page).getByText('Sandbox ready')).toBeVisible();
    await expect(status).toHaveText('Starting Claude Code…');

    await emitRecords(request, [tells(4, happened('init'))]);
    await expect(status).toHaveText('Waiting for the first response…');
    await expect(pill(page)).toHaveText(/^Awaiting reply \d+s$/);
    expect(await seconds()).toBeLessThan(8);

    await emitRecords(request, [tells(5, text('I will list the files.'))]);
    await expect(transcript(page).getByText('I will list the files.')).toBeVisible();
    await expect(status).toHaveText('Thinking…');
    await expect(pill(page)).toHaveText(/^Thinking /);
  });

  test('while the model provider refuses a request, the pill and the Trajectory say it is retried', async ({
    page,
    request,
  }) => {
    await run(request, [...setUp(), text('I will list the files.', at(40, 1))]);
    await page.goto('/source');
    await expect(pill(page)).toHaveText(/^Thinking /);
    const refused = { attempt: 1, max_retries: 15, retry_delay_ms: 35_000, error_status: 429 };
    await emitRecords(request, [tells(5, happened('api_retry', refused))]);
    await expect(
      transcript(page).getByText(/^The model provider is busy\. Retrying/),
    ).toBeVisible();
    await expect(pill(page)).toHaveText(/^Retrying /);

    await openView(page, 'trajectory');
    const status = page.getByRole('status', { name: 'Agent status' });
    await expect(status).toHaveText('Retrying the model request…');

    await emitRecords(request, [tells(6, thinking('The files are listed.'))]);
    await expect(status).toHaveText('Thinking…');
    await expect(pill(page)).toHaveText(/^Thinking /);
  });

  test('the run is finishing everywhere until its stream says it ended, then done everywhere', async ({
    page,
    request,
  }) => {
    await run(request, [...setUp(), text('I will list the files.', at(40))]);
    await page.goto('/source');
    await expect(pill(page)).toHaveText(/^Thinking 1m \d+s$/);
    await expect(sidebarIcon(page)).toHaveAccessibleName(/^Running/);

    await emitRecords(request, [
      tells(5, text('The workspace has two files.')),
      tells(6, happened('result')),
    ]);
    await expect(transcript(page).getByText('The workspace has two files.')).toBeVisible();
    await expect(pill(page)).toHaveText(/^Finishing /);
    await expect(page.getByRole('status', { name: 'Agent status' })).toHaveText('Finishing…');
    await expect(page.getByText('Agent finished', { exact: true })).toHaveCount(0);
    await expect(page.getByText('In progress', { exact: true })).toHaveCount(0);
    await expect(page.getByRole('button', { name: /^Stop/ })).toBeVisible();
    await expect(sidebarIcon(page)).toHaveAccessibleName(/^Running/);

    await page.route('**/api/v1/agent/jobs/source/artifacts/images**', (route) =>
      route.fulfill({ json: { images: [], truncated: false } }),
    );
    const config = {
      jobs: {
        source: { state: 'succeeded', conversation_state: 'idle', finished_at: ago(0) },
      },
    };
    await configure(request, config);
    await expect(pill(page)).toHaveText(/^Done 1m \d+s$/);
    await expect(page.getByText('Agent finished', { exact: true })).toHaveCount(0);
    await expect(page.getByRole('status', { name: 'Agent status' })).toHaveCount(0);
    await expect(page.getByRole('button', { name: /^Stop/ })).toHaveCount(0);
    // A turn that is done and on screen has no mark in the sidebar, only its words.
    await expect(sidebarIcon(page)).toHaveCount(0);
    await expect(sidebarLink(page)).toHaveAccessibleDescription(/^Done/);
  });
});

test('the pill keeps its width while a run starts in an 884px window', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 884, height: 685 });
  await run(request, [happened('started', {}, at(75))], 75);
  await page.goto('/source');
  await expect(pill(page)).toHaveText(/^Setting up 1m \d+s$/);
  const { width } = await box(pill(page));
  await emitRecords(request, [tells(2, happened('workspace_preparing'))]);
  await expect(pill(page)).toHaveText(/^Starting agent 1m \d+s$/);
  expect((await box(pill(page))).width).toBe(width);
  await emitRecords(request, [tells(3, happened('turn_started'))]);
  await expect(pill(page)).toHaveText(/^Awaiting reply 1m \d+s$/);
  expect((await box(pill(page))).width).toBe(width);
});

for (const width of [1440, 1084, 884]) {
  test(`the status pill fits the header beside the title at ${width}px`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width, height: 685 });
    await page.goto('/source');
    await expect(pill(page)).toHaveText('Done');
    const header = taskHeader(page);
    const titleRow = header.locator('.agent-conversation-context');
    const idle = await box(header);
    const idleTitleRow = await box(titleRow);

    await run(request, [
      ...setUp(),
      call('commandExecution', 'npm test', null, { state: 'open', ...at(12) }),
    ]);
    await page.goto('/source');
    await expect(pill(page)).toHaveText(/^Running tool 1m \d+s$/);
    const shown = await box(pill(page));
    const bounds = await box(header);
    expect(shown.x).toBeGreaterThanOrEqual(bounds.x);
    expect(shown.x + shown.width).toBeLessThanOrEqual(bounds.x + bounds.width + 0.5);
    const title = await box(header.locator('.agent-conversation-title'));
    const middle = shown.y + shown.height / 2;
    expect(middle).toBeGreaterThan(title.y);
    expect(middle).toBeLessThan(title.y + title.height);
    expect(title.width).toBeGreaterThan(40);
    expect(shown.x).toBeGreaterThanOrEqual(title.x + title.width);
    const views = await box(page.getByRole('navigation', { name: 'Run views' }));
    if (views.y > title.y + title.height) expect(shown.y + shown.height).toBeLessThan(views.y);
    const menu = await box(page.getByRole('button', { name: 'Task actions', exact: true }));
    expect(menu.x).toBeGreaterThanOrEqual(shown.x + shown.width);
    expect(menu.x + menu.width).toBeLessThanOrEqual(width);
    expect(Math.abs(menu.y + menu.height / 2 - middle)).toBeLessThan(4);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    expect((await box(titleRow)).height).toBeLessThanOrEqual(idleTitleRow.height + 0.5);
    expect(bounds.height).toBeLessThanOrEqual(idle.height + 0.5);
  });
}

const SIGN_IN_DETAIL =
  'Codex is not signed in to ChatGPT in this chat. Open this chat’s Terminal tab, choose ' +
  'Sign in to ChatGPT, finish signing in there, and send your message again. ' +
  '(subscription_sign_in_required)';

const ON_PLAN = { runtime: 'codex', model: 'gpt-5.5', model_connection_id: 'sub_codex' };

async function offerPlan(page: Page) {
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
}

test('a running turn waits for its owner’s sign-in in the pill, the sidebar and a card, then goes on', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 1084, height: 685 });
  await offerPlan(page);
  await run(
    request,
    [
      happened('started', {}, at(20)),
      happened('workspace_preparing', {}, at(20, 5)),
      happened('subscription_sign_in_waiting', { runtime: 'codex' }, { state: 'open', ...at(10) }),
    ],
    20,
    { ...ON_PLAN, waiting_for_sign_in: true },
  );
  await page.goto('/source');
  const title = page.getByText('Sign in to ChatGPT to start Codex', { exact: true });
  await expect(title).toBeVisible();
  await expect(page.getByRole('button', { name: 'Sign in to ChatGPT' })).toBeVisible();
  await expect(pill(page)).toHaveText(/^Waiting for sign-in \d+s$/);
  await expect(sidebarIcon(page)).toHaveAccessibleName(/^Waiting for sign-in/);
  await expect(page.getByText(/^Starting/)).toHaveCount(0);
  await expect(page.getByRole('button', { name: /^Stop/ })).toBeVisible();

  await emitRecords(request, [ends(3)]);
  await configure(request, { jobs: { source: { waiting_for_sign_in: false } } });
  await expect(title).toHaveCount(0);
  await expect(pill(page)).toHaveText(/^Starting agent \d+s$/);
  await expect(sidebarIcon(page)).toHaveAccessibleName(/^Running/);
});

// With a time of hours the English state is the widest the pill gets, and the pill grows for it.
for (const { seconds, clock } of [
  { seconds: 5, clock: '5s' },
  { seconds: 23 * 3600 + 59 * 60, clock: '23h 59m' },
]) {
  test(`a run of ${clock} waiting for its owner’s sign-in reads alike in the pill and the sidebar`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width: 1084, height: 685 });
    await offerPlan(page);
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
    await configure(request, config);
    await page.route('**/api/v1/agent/jobs/source/artifacts/images**', (route) =>
      route.fulfill({ json: { images: [], truncated: false } }),
    );
    await page.goto('/source');

    await expect(page.getByRole('button', { name: 'Sign in to ChatGPT' })).toBeVisible();
    await expect(pill(page)).toHaveText(`Waiting for sign-in ${clock}`);
    await expect(pill(page)).toHaveAttribute('title', `Waiting for sign-in · ${clock}`);
    const words = pill(page).locator('.agent-conversation-state > :last-child');
    for (const part of [pill(page), words]) {
      const cut = await part.evaluate((element) => element.scrollWidth - element.clientWidth);
      expect(cut).toBeLessThanOrEqual(0);
    }
    await expect(page.getByRole('button', { name: /^Stop/ })).toHaveCount(0);
    await expect(sidebarIcon(page)).toHaveAccessibleName(/^Waiting for sign-in/);
    const dot = pill(page).locator('span').first();
    const glyph = sidebarIcon(page).locator('svg');
    const colour = await glyph.evaluate((svg) => getComputedStyle(svg).color);
    expect(await dot.evaluate((span) => getComputedStyle(span).backgroundColor)).toBe(colour);

    const shown = await box(pill(page));
    const title = await box(taskHeader(page).locator('.agent-conversation-title'));
    const middle = shown.y + shown.height / 2;
    expect(middle).toBeGreaterThan(title.y);
    expect(middle).toBeLessThan(title.y + title.height);
    expect(title.width).toBeGreaterThan(40);
    const menu = await box(page.getByRole('button', { name: 'Task actions', exact: true }));
    expect(menu.x).toBeGreaterThanOrEqual(shown.x + shown.width);
    expect(menu.x + menu.width).toBeLessThanOrEqual(1084);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(1084);
  });
}
