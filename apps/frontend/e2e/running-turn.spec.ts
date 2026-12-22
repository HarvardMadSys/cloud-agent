import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { box, configure, emit, event, noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

const COMMAND = 'for i in 1 2 3 4 5 6; do echo "step $i"; sleep 5; done';

function printed(id: number, text: string) {
  return event(id, 'raw', {
    protocol: 'codex-app-server',
    notification: {
      method: 'item/commandExecution/outputDelta',
      params: { itemId: 'call_1', delta: text },
    },
  });
}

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

  test('one line says which command runs and for how long since it started', async ({
    page,
    request,
  }) => {
    await run(request);
    await openRunningTurn(page);
    const status = page.getByRole('status', { name: 'Agent status' });
    await expect(status).toHaveText(`Running ${COMMAND}`);
    const elapsed = page.getByRole('timer', { name: 'Elapsed activity time' });
    await expect(elapsed).toHaveText(/^\d+s$/);
    expect(Number.parseInt((await elapsed.textContent()) ?? '', 10)).toBeGreaterThanOrEqual(12);
    await expect(page.getByText('In progress', { exact: true })).toHaveCount(0);
    // The Detailed transcript lists its details.
    await page.getByRole('button', { name: /^Activity/ }).click();
    await page.getByRole('menuitemradio', { name: /^Detailed/ }).click();
    await expect(
      page.getByText('Still running. The result appears here when the call ends.'),
    ).toBeVisible();
  });

  test('a Codex command’s latest output shows under the line in a box that keeps its height', async ({
    page,
    request,
  }) => {
    await run(request);
    await openRunningTurn(page);
    const toggle = page.getByRole('list', { name: 'Tool calls' }).getByRole('listitem').first();

    await expect
      .poll(async () => (await emit(request, { job: 'source' })).streams)
      .toBeGreaterThan(0);
    await emit(request, { job: 'source', events: [printed(6, 'step 1\n')] });
    const output = page.getByRole('group', { name: 'Latest output', exact: true });
    await expect(output).toHaveText('step 1');
    const first = await box(output);
    const before = await box(toggle);

    await emit(request, { job: 'source', events: [printed(7, 'step 2\nstep 3\nstep 4\n')] });
    await expect(output.locator('div')).toHaveText(['step 2', 'step 3', 'step 4']);
    const later = await box(output);
    expect(later.height).toBeCloseTo(first.height, 0);
    expect(later.y).toBeCloseTo(first.y, 0);
    expect((await box(toggle)).y).toBeCloseTo(before.y, 0);
  });
});

for (const { width, view } of [
  { width: 884, view: 'Compact' },
  { width: 404, view: 'Standard' },
]) {
  test(`usage that arrives mid-run does not move the tool call’s chip (${view}, ${width}px)`, async ({
    page,
    request,
  }) => {
    // A transcript that scrolls keeps the reader's place by changing its scroll offset, which hides
    // a row inserted above the toggle; this one fits in its window.
    await page.setViewportSize({ width, height: 900 });
    await run(request);
    await openRunningTurn(page);
    await page.getByRole('button', { name: /^Activity/ }).click();
    await page.getByRole('menuitemradio', { name: new RegExp(`^${view}`) }).click();
    await expect(page.getByRole('menu')).toHaveCount(0);
    const transcript = page.getByRole('region', { name: 'Task progress', exact: true });
    expect(
      await transcript.evaluate((view) => view.scrollHeight - view.clientHeight),
    ).toBeLessThanOrEqual(0);
    const toggle = page.getByRole('list', { name: 'Tool calls' }).getByRole('listitem').first();
    await expect(toggle).toBeVisible();
    const before = await box(toggle);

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
    const after = await box(toggle);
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
    const header = page.locator('header.agent-conversation-header');
    const idle = await box(header);

    await run(request);
    await openRunningTurn(page);
    if (width >= 640) {
      await expect(page.getByRole('button', { name: /^Changes/ })).toBeVisible();
    }
    const tabs = await middle(page.getByRole('navigation', { name: 'Run views' }));
    for (const control of [
      page.getByRole('button', { name: /^Activity: Compact/ }),
      page.getByRole('button', { name: /^Stop/ }),
      page.locator('button[aria-controls="job-workspace-pane"]'),
    ]) {
      expect(Math.abs((await middle(control)) - tabs)).toBeLessThan(2);
    }
    expect((await box(header)).height).toBeLessThanOrEqual(idle.height + 0.5);

    const activity = page.getByRole('button', { name: 'Activity: Compact', exact: true });
    await expect(activity).toHaveAttribute('title', 'Activity: Compact');
    expect((await box(activity)).width).toBeLessThan(64);
  });
}
