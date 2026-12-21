import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Only a browser lays out a trajectory row, so whether a tool call's row stays
// one line is measured here. A row showed the call's arguments as JSON, which
// cut off what the call was for, and a command's output from its first line.
// The row now reads a command as its description, `$ command` and its last
// line of output, a read as its file and lines, and a change as its file and
// the lines it adds and removes. The inspector and Detailed chat show the
// rest: a command's exit code and the end of its output, and a change as a
// diff.

// One turn as Claude Code records it: a message, then four calls it made.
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

async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

async function box(locator: Locator) {
  const found = await locator.boundingBox();
  if (!found) throw new Error('Not laid out');
  return found;
}

async function openTrajectory(page: Page) {
  await page.goto('/source');
  await page
    .getByRole('navigation', { name: 'Run views' })
    .getByRole('button', { name: 'trajectory' })
    .click();
}

/** The trajectory row whose tool label reads `tool`. */
function row(page: Page, tool: string) {
  return page.locator('button').filter({ has: page.getByText(tool, { exact: true }) });
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  const config = { threadEvents: { source: storedEvents() } };
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

for (const width of [1046, 404]) {
  test(`a tool call's trajectory row reads as what it asked for, on one line, at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 685 });
    await openTrajectory(page);

    const bash = row(page, 'Bash');
    await expect(bash).toContainText('Run the handler tests$ pytest -q tests/test_handlers.py');
    // The last line the command printed, where it says how it ended.
    await expect(bash).toContainText('→1 failed, 30 passed in 0.42s');
    await expect(bash).not.toContainText('test_case_0');
    await expect(row(page, 'Read')).toContainText('apps/api/handlers.pylines 40–69');
    await expect(row(page, 'Edit')).toContainText('apps/api/handlers.py+2 −1');
    await expect(row(page, 'Write')).toContainText('tests/test_handlers.py+5');
    for (const tool of ['Bash', 'Read', 'Edit', 'Write']) {
      await expect(row(page, tool)).not.toContainText('{"');
    }

    // Every row is as tall as the message's row: one line, whatever it holds.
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

// The trajectory's overview and the message box leave its step list a sliver
// of a 685px window, so these open a row in a taller one.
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
  // The output after the exit code line, which the badge shows.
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
  // A screen reader hears how each line changed; the drawn sign is hidden from it.
  expect(await diff.textContent()).toContain('Removed: -    return None');
  expect(await diff.textContent()).toContain('Added: +    return {}');
});

test('a tool call’s chip in Chat opens that call’s step, under its message', async ({ page }) => {
  await page.setViewportSize({ width: 1046, height: 685 });
  await page.goto('/source');
  await page.getByRole('button', { name: /^Inspect Bash: / }).click();

  const inspector = page.locator('#job-inspector-pane');
  await expect(inspector.getByRole('region', { name: 'Command' })).toContainText(
    '$ pytest -q tests/test_handlers.py',
  );
  // Hierarchy leads up to the message that made the call.
  await inspector.getByRole('button', { name: 'Assistant message ›' }).click();
  await expect(inspector).toContainText('I will make an empty request return {}.');
});

test('Detailed chat shows a command after `$`, and a change as a diff', async ({ page }) => {
  await page.setViewportSize({ width: 1046, height: 685 });
  await page.goto('/source');
  await page.getByRole('button', { name: /^Activity/ }).click();
  await page.getByRole('menuitemradio', { name: /^Detailed/ }).click();
  await expect(page.getByRole('menu')).toHaveCount(0);

  const transcript = page.getByRole('region', { name: 'Task progress', exact: true });
  // The command alone, after the gutter's `$`, which is drawn and not copied.
  const command = transcript.locator('pre', { hasText: /^pytest -q tests\/test_handlers\.py$/ });
  await expect(command).toBeVisible();
  expect(await command.evaluate((pre) => getComputedStyle(pre, '::before').content)).toBe('"$"');
  await expect(transcript).not.toContainText('"command"');
  await expect(transcript).toContainText('Exit code 1');
  const diff = transcript.getByLabel('Change to apps/api/handlers.py');
  await expect(diff).toBeVisible();
  expect(await diff.textContent()).toContain('+    # An empty request has an empty answer.');
  await expect(transcript.getByLabel('Change to tests/test_handlers.py')).toContainText(
    'def test_empty():',
  );
});
