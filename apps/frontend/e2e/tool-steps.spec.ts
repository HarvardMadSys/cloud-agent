import { type Page } from '@playwright/test';
import { chooseLevel, evidence, stepRow } from './chatLevels';
import { box, configure, noUnknownCalls, openTrajectory, view } from './fixture';
import { expect, test } from './network-change';

const OUTPUT = [
  'Exit code 1',
  ...Array.from({ length: 30 }, (_, index) => `tests/test_handlers.py::test_case_${index} PASSED`),
  'FAILED tests/test_handlers.py::test_empty - assert None == {}',
  '1 failed, 30 passed in 0.42s',
].join('\n');

const CALLS: { name: string; input: Record<string, unknown>; result: string; error?: boolean }[] = [
  {
    name: 'Read',
    input: { file_path: 'apps/api/handlers.py', offset: 40, limit: 30 },
    result: '    40→def handle():\n    41→    return None',
  },
  {
    name: 'Edit',
    input: {
      file_path: 'apps/api/handlers.py',
      old_string: '    return None',
      new_string: '    # An empty request has an empty answer.\n    return {}',
    },
    result: 'The file apps/api/handlers.py has been updated.',
  },
  {
    name: 'Write',
    input: {
      file_path: 'tests/test_handlers.py',
      content:
        'from apps.api.handlers import handle\n\n\ndef test_empty():\n    assert handle() == {}\n',
    },
    result: 'File created successfully at: tests/test_handlers.py',
  },
  {
    name: 'Bash',
    input: {
      command: 'pytest -q tests/test_handlers.py',
      description: 'Run the handler tests',
    },
    result: OUTPUT,
    error: true,
  },
];

function stored(id: number, eventType: string, payload: Record<string, unknown>) {
  return {
    id,
    attempt_id: 1,
    seq: id,
    event_type: eventType,
    payload,
    created_at: `2026-10-17T00:00:${String(id).padStart(2, '0')}Z`,
    job_id: 'source',
    turn_no: 1,
  };
}

function storedEvents() {
  return [
    stored(1, 'message', { text: 'I will make an empty request return {}.', usage_id: 'msg_1' }),
    ...CALLS.flatMap(({ name, input, result, error }, index) => [
      stored(index * 2 + 2, 'tool_use', { id: `t${index + 1}`, name, input, usage_id: 'msg_1' }),
      stored(index * 2 + 3, 'tool_result', {
        tool_use_id: `t${index + 1}`,
        content: result,
        ...(error ? { is_error: true } : {}),
      }),
    ]),
  ];
}

function row(page: Page, tool: string) {
  return page.locator('button').filter({ has: page.getByText(tool, { exact: true }) });
}

test.beforeEach(async ({ request }) => {
  const config = { threadEvents: { source: storedEvents() } };
  await configure(request, config);
});
test.afterEach(noUnknownCalls);

for (const width of [1046, 404]) {
  test(`a tool call's trajectory row reads as what it asked for, on one line, at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 685 });
    await openTrajectory(page);

    const bash = row(page, 'Bash');
    await expect(bash).toContainText('Run the handler tests$ pytest -q tests/test_handlers.py');
    await expect(bash).toContainText('→1 failed, 30 passed in 0.42s');
    await expect(bash).not.toContainText('test_case_0');
    await expect(row(page, 'Read')).toContainText('apps/api/handlers.pylines 40–69');
    await expect(row(page, 'Edit')).toContainText('apps/api/handlers.py+2 −1');
    await expect(row(page, 'Write')).toContainText('tests/test_handlers.py+5');
    for (const tool of ['Bash', 'Read', 'Edit', 'Write']) {
      await expect(row(page, tool)).not.toContainText('{"');
    }

    const message = page.locator('button').filter({ hasText: 'I will make an empty request' });
    const line = (await box(message.first())).height;
    for (const tool of ['Bash', 'Read', 'Edit', 'Write']) {
      expect((await box(row(page, tool))).height).toBeLessThanOrEqual(line + 0.5);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    );
  });
}

test('results start at one place, whatever the tool’s name and the duration', async ({
  page,
  request,
}) => {
  const calls = [
    { name: 'Bash', input: { command: 'ls' }, seconds: 0.2 },
    { name: 'TaskUpdate', input: { taskId: '1', status: 'completed' }, seconds: 81 },
    { name: 'mcp__tracker__search_issues', input: { query: 'open' }, seconds: 4 },
  ];
  const events = calls.flatMap(({ name, input, seconds }, index) => {
    const at = (offset: number) =>
      new Date(Date.UTC(2026, 9, 17, 0, index * 5) + offset * 1000).toISOString();
    const use = { id: `r${index}`, name, input, usage_id: 'msg_1' };
    const result = { tool_use_id: `r${index}`, content: 'done' };
    return [
      { ...stored(index * 2 + 1, 'tool_use', use), created_at: at(0) },
      { ...stored(index * 2 + 2, 'tool_result', result), created_at: at(seconds) },
    ];
  });
  await configure(request, { threadEvents: { source: events } });
  await page.setViewportSize({ width: 1440, height: 900 });
  await openTrajectory(page);

  const starts = await Promise.all(
    calls.map(
      async ({ name }) => (await box(row(page, name).getByText('done', { exact: true }))).x,
    ),
  );
  for (const start of starts) expect(start).toBeCloseTo(starts[0], 0);
});

// 901px and 965px of window leave the list 576px, where rows split into halves, and 640px.
for (const width of [901, 965, 1440]) {
  test(`a subagent’s call with a long name keeps to its half and shows its arguments, at ${width}px`, async ({
    page,
    request,
  }) => {
    const name = 'mcp__github_enterprise__create_pull_request';
    const input = { title: 'Fix the empty request', base: 'dev' };
    const events = [
      stored(1, 'tool_use', { id: 'agent', name: 'Agent', input: { description: 'Look' } }),
      stored(2, 'tool_use', { id: 'pr', name, input, parent_tool_use_id: 'agent' }),
      stored(3, 'tool_result', {
        tool_use_id: 'pr',
        content: 'Created pull request 12',
        parent_tool_use_id: 'agent',
      }),
      stored(4, 'tool_result', { tool_use_id: 'agent', content: 'Looked' }),
    ];
    await configure(request, { threadEvents: { source: events } });
    await page.setViewportSize({ width, height: 900 });
    await openTrajectory(page);

    const call = row(page, name);
    await expect(call).toContainText('↳ Subagent');
    expect((await box(call)).width).toBeGreaterThanOrEqual(576);
    const label = await box(call.getByText(name, { exact: true }));
    const words = await box(call.getByText('{"title"'));
    const arrow = await box(call.getByText('→', { exact: true }));
    expect(label.x + label.width).toBeLessThanOrEqual(words.x);
    expect(words.x + words.width).toBeLessThanOrEqual(arrow.x);
    expect(label.width).toBeGreaterThanOrEqual(60);
    expect(words.width).toBeGreaterThanOrEqual(60);
  });
}

// The overview and the message box leave the step list a sliver of a 685px window.
test('a failed command’s details show its exit code and the end of its output', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 1000 });
  await openTrajectory(page);
  await row(page, 'Bash').click();

  const inspector = page.locator('#job-inspector-pane');
  const command = inspector.getByRole('region', { name: 'Command' });
  await expect(command).toContainText('Run the handler tests');
  await expect(command).toContainText('$ pytest -q tests/test_handlers.py');
  await expect(command).toContainText('Exit code 1');
  await expect(inspector).toContainText('End of output');
  await expect(inspector).toContainText('last 12 of 32 lines');
  await expect(inspector).toContainText('1 failed, 30 passed in 0.42s');
});

test('a change’s details show it as a diff', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 1000 });
  await openTrajectory(page);
  await row(page, 'Edit').click();

  const diff = page
    .locator('#job-inspector-pane')
    .getByRole('region', { name: 'File change' })
    .getByRole('group', { name: 'Change to apps/api/handlers.py' });
  await expect(diff).toBeVisible();
  expect(await diff.textContent()).toContain('Removed: -    return None');
  expect(await diff.textContent()).toContain('Added: +    return {}');
});

test('Open in Trajectory in Chat opens that call’s step, under its message', async ({ page }) => {
  await page.setViewportSize({ width: 1046, height: 685 });
  await page.goto('/source');
  await stepRow(page, 'Run the handler tests').click();
  await page.getByRole('button', { name: 'Open in Trajectory: Run the handler tests' }).click();

  const inspector = page.locator('#job-inspector-pane');
  await expect(inspector.getByRole('region', { name: 'Command' })).toContainText(
    '$ pytest -q tests/test_handlers.py',
  );
  await inspector.getByRole('button', { name: 'Assistant message ›' }).click();
  await expect(inspector).toContainText('I will make an empty request return {}.');
});

test('Detailed chat shows a command after `$`, and a change as a diff', async ({ page }) => {
  await page.setViewportSize({ width: 1046, height: 685 });
  await page.goto('/source');
  await chooseLevel(page, 'Detailed');

  const tests = evidence(page, 'Run the handler tests');
  await expect(tests.getByRole('group', { name: 'Command' })).toHaveText(
    '$ pytest -q tests/test_handlers.py',
  );
  await expect(tests).toContainText('Exit code 1');
  const transcript = view(page);
  await expect(transcript).not.toContainText('"command"');
  const diff = transcript.getByRole('group', { name: 'Change to apps/api/handlers.py' });
  await expect(diff).toBeVisible();
  expect(await diff.textContent()).toContain('+    # An empty request has an empty answer.');
  await expect(
    transcript.getByRole('group', { name: 'Change to tests/test_handlers.py' }),
  ).toContainText('def test_empty():');
  // Each call is drawn once: the command, its output and the diffs are under their own rows.
  await expect(transcript.getByText('pytest -q tests/test_handlers.py')).toHaveCount(1);
});
