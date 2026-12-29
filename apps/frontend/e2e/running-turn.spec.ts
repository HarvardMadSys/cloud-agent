import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { chooseLevel, evidence, stepRow, workLines } from './chatLevels';
import { box, configure, emit, event, noUnknownCalls, taskHeader, view } from './fixture';
import { expect, test } from './network-change';

const COMMAND = 'for i in 1 2 3 4 5 6; do echo "step $i"; sleep 5; done';
/** The command's row, which says what it runs. */
const TITLE = `Run ${COMMAND}`;

function runningTurn() {
  return [
    event(1, 'lifecycle', { phase: 'started' }, 60),
    event(2, 'lifecycle', { phase: 'workspace_ready' }, 58),
    event(3, 'lifecycle', { phase: 'turn_started' }, 57),
    event(4, 'message', { text: 'I will run the loop and watch its output.' }, 40),
    event(5, 'tool_use', { id: 'call_1', name: 'commandExecution', input: COMMAND }, 12),
  ];
}

async function run(request: APIRequestContext) {
  const config = {
    jobs: {
      source: { state: 'running', conversation_state: 'running', current_attempt_id: 1 },
    },
    threadEvents: { source: runningTurn() },
    changes: { source: [{ code: 'M', path: 'src/app.ts' }] },
  };
  await configure(request, config);
}

async function middle(locator: Locator) {
  const { y, height } = await box(locator);
  return y + height / 2;
}

async function openRunningTurn(page: Page) {
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Stop', exact: false })).toBeVisible();
}

test.afterEach(noUnknownCalls);

test.describe('in an 884px window', () => {
  test.use({ viewport: { width: 884, height: 685 } });

  test('one row says which command runs and for how long since it started', async ({
    page,
    request,
  }) => {
    await run(request);
    await openRunningTurn(page);
    const row = stepRow(page, TITLE);
    await expect(row.locator('[data-step-result]')).toHaveText('Running');
    // The row's clock is the only one. A screen reader hears the command from the status.
    const elapsed = view(page).locator('[role="timer"]');
    await expect(elapsed).toHaveText(/^\d+s$/);
    await expect(row.locator('[role="timer"]')).toHaveCount(1);
    expect(Number.parseInt((await elapsed.textContent()) ?? '', 10)).toBeGreaterThanOrEqual(12);
    await expect(page.getByRole('status', { name: 'Agent status' })).toHaveText(
      `Running ${COMMAND}`,
    );
    await expect(page.getByText('In progress', { exact: true })).toHaveCount(0);
    // Open, it says where the result will be.
    await chooseLevel(page, 'Detailed');
    await expect(evidence(page, TITLE)).toContainText('Still running.');
  });
});

for (const { width, level } of [
  { width: 884, level: 'Compact' },
  { width: 404, level: 'Standard' },
] as const) {
  test(`usage that arrives mid-run does not move what the agent is doing (${level}, ${width}px)`, async ({
    page,
    request,
  }) => {
    // A transcript that scrolls keeps the reader's place by changing its scroll offset, which hides
    // a row inserted above the running call; this one fits in its window.
    await page.setViewportSize({ width, height: 900 });
    await run(request);
    await openRunningTurn(page);
    await chooseLevel(page, level);
    expect(
      await view(page).evaluate((region) => region.scrollHeight - region.clientHeight),
    ).toBeLessThanOrEqual(0);
    const doing = level === 'Compact' ? workLines(page) : stepRow(page, TITLE);
    await expect(doing).toContainText(TITLE);
    const before = await box(doing);

    await expect
      .poll(async () => (await emit(request, { job: 'source' })).changeStreams)
      .toBeGreaterThan(0);
    await emit(request, {
      job: 'source',
      usage: { normalized_input_tokens: 12000, input_tokens: 12000, output_tokens: 900 },
      source: 'provided',
    });
    await expect(page.getByRole('region', { name: 'Usage', exact: true })).toHaveText(
      /^Ran on a model this deployment provides/,
    );
    await expect(page.getByText('12K input tokens')).toHaveCount(0);
    const after = await box(doing);
    expect(after.y).toBeCloseTo(before.y, 0);
    expect(after.x).toBeCloseTo(before.x, 0);
  });
}

for (const width of [1440, 1280, 1024, 884, 404]) {
  test(`the header keeps its controls on one row with Changes and Stop at ${width}px`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width, height: 685 });
    await page.goto('/source');
    await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
    const header = taskHeader(page);
    const idle = await box(header);

    await run(request);
    await openRunningTurn(page);
    if (width >= 640) {
      await expect(page.getByRole('button', { name: /^Changes/ })).toBeVisible();
    }
    const tabs = await middle(page.getByRole('navigation', { name: 'Run views' }));
    for (const control of [
      page.getByRole('button', { name: /^Activity: Standard/ }),
      // On a phone it is in the message box.
      ...(width < 640 ? [] : [page.getByRole('button', { name: /^Stop/ })]),
      page.locator('button[aria-controls="job-workspace-pane"]'),
    ]) {
      expect(Math.abs((await middle(control)) - tabs)).toBeLessThan(2);
    }
    expect((await box(header)).height).toBeLessThanOrEqual(idle.height + 0.5);

    const activity = page.getByRole('button', { name: 'Activity: Standard', exact: true });
    await expect(activity).toHaveAttribute('title', 'Activity: Standard');
    expect((await box(activity)).width).toBeLessThan(64);
  });
}
