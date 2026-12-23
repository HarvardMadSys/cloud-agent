// What a run says while it makes its owner wait: how long the sandbox takes to set up, and what a
// running command has printed.
import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import {
  ago,
  box,
  configure,
  emitEvents,
  event,
  noUnknownCalls,
  pill,
  STANDARD_ACTIVITY,
  view,
} from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

const COMMAND = 'for i in $(seq 50); do echo "tick $i"; sleep 0.2; done';

async function run(
  request: APIRequestContext,
  events: unknown[],
  seconds: number,
  fields: Record<string, unknown> = {},
) {
  const source = {
    state: 'running',
    conversation_state: 'running',
    current_attempt_id: 1,
    started_at: ago(seconds),
    ...fields,
  };
  await configure(request, { jobs: { source }, threadEvents: { source: events } });
}

/** The seconds a line of `locator` ends with, such as "Setting up sandbox…12s". */
async function seconds(locator: Locator): Promise<number> {
  return Number.parseFloat(/([\d.]+)s$/.exec((await locator.innerText()).trim())?.[1] ?? '');
}

const status = (page: Page) => page.getByRole('status', { name: 'Agent status' });
/** The running command's row, and its last printed line, which stands where the result will. */
const step = (page: Page) => view(page).locator('[data-block-key="source:e5"]');
const output = (page: Page) => step(page).locator('[data-step-result] [aria-hidden]');

test.beforeEach(async ({ page }) => {
  await page.setViewportSize({ width: 1084, height: 685 });
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await page.addInitScript(([key, level]) => localStorage.setItem(key, level), STANDARD_ACTIVITY);
});
test.afterEach(noUnknownCalls);

test('the sandbox’s setup has one clock, from the run’s start until it is ready', async ({
  page,
  request,
}) => {
  await run(request, [], 20);
  await page.goto('/source');
  await expect(status(page)).toHaveText('Setting up sandbox…');
  const elapsed = page.getByRole('timer', { name: 'Elapsed activity time' });
  expect(await seconds(elapsed)).toBeGreaterThanOrEqual(20);

  // The host records nothing before the container runs.
  await emitEvents(request, [event(1, 'lifecycle', { phase: 'started' })]);
  const row = view(page).locator('[data-block-key="source:e1"]');
  await expect(row).toHaveText(/^Setting up sandbox…/);
  expect(await seconds(row)).toBeGreaterThanOrEqual(20);

  await emitEvents(request, [event(2, 'lifecycle', { phase: 'workspace_ready' })]);
  await expect(row).toHaveText(/^Sandbox ready/);
  const took = await seconds(row);
  expect(took).toBeGreaterThanOrEqual(20);
  // The header counts the same run in whole seconds, so it is there by its next tick.
  await expect.poll(() => seconds(pill(page))).toBeGreaterThanOrEqual(Math.floor(took));
});

/** What OpenCode's shell tool sends for each piece a command prints: all it has printed so far. */
function soFar(id: number, printed: string) {
  const part = {
    id: 'part_1',
    messageID: 'message_1',
    sessionID: 'session_1',
    type: 'tool',
    tool: 'bash',
    callID: 'call_1',
    state: {
      metadata: { output: printed },
      status: 'running',
      input: { command: COMMAND },
      time: { start: 1 },
    },
  };
  const native = { type: 'message.part.updated', properties: { sessionID: 'session_1', part } };
  return event(id, 'raw', {
    text: JSON.stringify({ bridge: 'event', turn_id: 'turn_1', event: native }),
  });
}

/** A piece a Codex command prints. */
function printed(id: number, delta: string) {
  const notification = {
    method: 'item/commandExecution/outputDelta',
    params: { itemId: 'call_1', delta },
  };
  return event(id, 'raw', { protocol: 'codex-app-server', notification });
}

for (const { runtime, name, first, later } of [
  {
    runtime: 'codex',
    name: 'commandExecution',
    first: printed(6, 'tick 1\n'),
    later: printed(7, 'tick 2\ntick 3\n\n'),
  },
  {
    runtime: 'opencode',
    name: 'bash',
    first: soFar(6, 'tick 1\n'),
    later: soFar(7, 'tick 1\ntick 2\ntick 3\n\n'),
  },
]) {
  test(`a running command’s latest line shows on one line that moves nothing (${runtime})`, async ({
    page,
    request,
  }) => {
    const input = runtime === 'codex' ? COMMAND : { command: COMMAND };
    await run(
      request,
      [
        event(1, 'lifecycle', { phase: 'started' }, 60),
        event(2, 'lifecycle', { phase: 'workspace_ready' }, 58),
        event(3, 'lifecycle', { phase: 'turn_started' }, 57),
        // Longer than the window, so that a line more would scroll the ones above it.
        event(4, 'message', { text: Array(40).fill('Looking at one more file.').join('\n\n') }, 40),
        event(5, 'tool_use', { id: 'call_1', name, input }, 12),
      ],
      60,
      { runtime },
    );
    await page.goto('/source');
    await expect(status(page)).toHaveText(`Running ${COMMAND}`);
    const heights = async () => [
      await view(page).evaluate((node) => node.scrollHeight),
      (await box(step(page))).y,
    ];
    const before = await heights();
    const rowHeight = (await box(step(page))).height;

    await emitEvents(request, [first]);
    await expect(output(page)).toHaveText('tick 1');
    expect(await heights()).toEqual(before);
    await emitEvents(request, [later]);
    await expect(output(page)).toHaveText('tick 3');
    expect(await heights()).toEqual(before);
    expect(await output(page).evaluate((node) => node.closest('[aria-live]'))).toBeNull();

    const result = { tool_use_id: 'call_1', content: 'tick 3', exit_code: 0 };
    await emitEvents(request, [event(8, 'tool_result', result)]);
    await expect(status(page)).toHaveText('Thinking…');
    // The result takes the output's place on the same line.
    await expect(output(page)).toHaveCount(0);
    expect((await box(step(page))).height).toBe(rowHeight);

    // What the agent does between two calls has a line as tall as a step's row, so the next call's
    // row takes its place and moves nothing.
    await settled(view(page));
    const between = await heights();
    expect(between[0] - before[0]).toBe(rowHeight);
    const next = { id: 'call_2', name, input: runtime === 'codex' ? 'ls' : { command: 'ls' } };
    await emitEvents(request, [event(9, 'tool_use', next)]);
    await expect(status(page)).toHaveText('Running ls');
    await expect(view(page).getByRole('button', { name: /^Run ls Running/ })).toBeVisible();
    await settled(view(page));
    expect(await heights()).toEqual(between);
  });
}
