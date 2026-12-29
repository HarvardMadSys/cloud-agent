// What a run says while it makes its owner wait: how long the sandbox takes to set up, and what a
// running command has printed.
import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import {
  ago,
  box,
  configure,
  emitRecords,
  noUnknownCalls,
  pill,
  STANDARD_ACTIVITY,
  view,
} from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';
import {
  at,
  attempt,
  call,
  ends,
  grows,
  happened,
  opens,
  regrows,
  setUp,
  tells,
  text,
  type Part,
} from './turns';

const COMMAND = 'for i in $(seq 50); do echo "tick $i"; sleep 0.2; done';

async function run(
  request: APIRequestContext,
  spans: Part[],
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
  await configure(request, { jobs: { source }, attempts: [attempt(spans)] });
}

/** The seconds a line of `locator` ends with, such as "Setting up sandbox…12s". */
async function seconds(locator: Locator): Promise<number> {
  return Number.parseFloat(/([\d.]+)s$/.exec((await locator.innerText()).trim())?.[1] ?? '');
}

const status = (page: Page) => page.getByRole('status', { name: 'Agent status' });
/** The running command's row, and its last printed line, which stands where the result will. */
const step = (page: Page) => view(page).locator('[data-block-key="source:e1:5"]');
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
  await emitRecords(request, [tells(1, happened('started'))]);
  const row = view(page).locator('[data-block-key="source:e1:1"]');
  await expect(row).toHaveText(/^Setting up sandbox…/);
  expect(await seconds(row)).toBeGreaterThanOrEqual(20);

  await emitRecords(request, [tells(2, happened('workspace_preparing'))]);
  await expect(row).toHaveText(/^Sandbox ready/);
  const took = await seconds(row);
  expect(took).toBeGreaterThanOrEqual(20);
  // The header counts the same run in whole seconds, so it is there by its next tick.
  await expect.poll(() => seconds(pill(page))).toBeGreaterThanOrEqual(Math.floor(took));
});

/** The number of the running command's span. */
const CALL = 5;

for (const { runtime, name, first, later } of [
  {
    runtime: 'codex',
    name: 'commandExecution',
    first: grows(CALL, 'tick 1\n'),
    later: grows(CALL, 'tick 2\ntick 3\n\n'),
  },
  {
    runtime: 'opencode',
    name: 'bash',
    first: grows(CALL, 'tick 1\n'),
    // All that it has printed so far.
    later: regrows(CALL, 'tick 1\ntick 2\ntick 3\n\n'),
  },
]) {
  test(`a running command’s latest line shows on one line that moves nothing (${runtime})`, async ({
    page,
    request,
  }) => {
    const command = (line: string) => (runtime === 'codex' ? line : { command: line });
    await run(
      request,
      [
        ...setUp(),
        // Longer than the window, so that a line more would scroll the ones above it.
        text(Array(40).fill('Looking at one more file.').join('\n\n'), at(40)),
        call(name, command(COMMAND), null, { state: 'open', ...at(12) }),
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

    await emitRecords(request, [first]);
    await expect(output(page)).toHaveText('tick 1');
    expect(await heights()).toEqual(before);
    await emitRecords(request, [later]);
    await expect(output(page)).toHaveText('tick 3');
    expect(await heights()).toEqual(before);
    expect(await output(page).evaluate((node) => node.closest('[aria-live]'))).toBeNull();

    await emitRecords(request, [ends(CALL, { output: 'tick 3', facts: { exit_code: 0 } })]);
    await expect(status(page)).toHaveText('Thinking…');
    // The result takes the output's place on the same line.
    await expect(output(page)).toHaveCount(0);
    await settled(view(page));
    expect((await box(step(page))).height).toBe(rowHeight);

    // What the agent does between two calls has a line as tall as a step's row, so the next call's
    // row takes its place and moves nothing.
    const between = await heights();
    expect(between[0] - before[0]).toBe(rowHeight);
    await emitRecords(request, [opens(CALL + 1, call(name, command('ls'), null))]);
    await expect(status(page)).toHaveText('Running ls');
    await expect(view(page).getByRole('button', { name: /^Run ls Running/ })).toBeVisible();
    await settled(view(page));
    expect(await heights()).toEqual(between);
  });
}
