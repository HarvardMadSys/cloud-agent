import { type Page } from '@playwright/test';
import { configure, noUnknownCalls, outlineGone } from './fixture';
import { expect, test } from './network-change';

function stored(id: number, jobId: string, turnNo: number, type: string, payload: object) {
  return {
    id,
    attempt_id: 1,
    seq: id,
    event_type: type,
    payload,
    created_at: `2026-12-01T00:00:0${id}Z`,
    job_id: jobId,
    turn_no: turnNo,
  };
}

/** A call and its result, as the host stores them. */
function call(id: number, name: string, input: object, result: object = {}) {
  const callId = `toolu_${id}`;
  return [
    stored(id, 'stopped', 2, 'tool_use', { id: callId, name, input }),
    stored(id + 1, 'stopped', 2, 'tool_result', {
      tool_use_id: callId,
      is_error: false,
      content: 'Done.',
      ...result,
    }),
  ];
}

const edit = (id: number, before: string, after: string) =>
  call(id, 'Edit', {
    file_path: '/workspace/wordstats/wordstats.py',
    old_string: before,
    new_string: after,
  });

const LEFT = [
  stored(1, 'source', 1, 'message', { text: 'The parser is fixed.' }),
  ...call(
    2,
    'Bash',
    { command: 'sleep 90 && echo warmup-done', run_in_background: true },
    {
      structured_output: {
        backgroundTaskId: 'b1',
        backgroundOutputPath: '/tmp/claude-11001/-workspace/5d0e/tasks/b1.output',
      },
    },
  ),
  ...edit(4, 'import re', 'import json'),
  ...edit(6, 'x = 1', 'count = 1'),
];

const EVENTS = [
  stored(1, 'source', 1, 'message', { text: 'The parser is fixed.' }),
  stored(2, 'stopped', 2, 'tool_use', { id: 't1', name: 'Bash', input: { command: 'npm test' } }),
];

function scrollPositions(page: Page) {
  return page.evaluate(() => {
    const menu = document.querySelector('[role="listbox"]')?.parentElement;
    // Not the head's: the app takes each script out of it once it has loaded.
    return [document.body, ...document.body.querySelectorAll<HTMLElement>('*')]
      .filter((element) => element !== menu)
      .map((element) => element.scrollTop)
      .concat(window.scrollY);
  });
}

test.beforeEach(async ({ request, page }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await configure(request, {
    jobs: {
      stopped: {
        title: 'Source conversation',
        task_prompt: 'Add a test for the parser',
        thread_id: 'thread-source',
        parent_job_id: 'source',
        turn_no: 2,
        state: 'cancelled',
        native_fork_available: false,
        native_fork_unavailable: 'not_succeeded',
        output_branch: 'agent/thread-source',
      },
    },
    threadEvents: { source: EVENTS, stopped: EVENTS },
    changes: { stopped: [{ code: ' M', path: 'src/parser.ts' }] },
  });
});
test.afterEach(noUnknownCalls);

test('a stopped run offers Resume, Retry and a fork from the run before it', async ({ page }) => {
  await page.setViewportSize({ width: 1046, height: 685 });
  await page.goto('/stopped');
  const transcript = page.getByRole('region', { name: 'Task progress' });
  await expect(transcript.getByText('Run stopped', { exact: true })).toBeVisible();
  await transcript.getByRole('button', { name: 'About Run stopped' }).click();
  await expect(page.getByRole('dialog', { name: 'About Run stopped' })).toContainText(
    'View changes shows every change in this task’s workspace, not only this run’s.',
  );
  await page.keyboard.press('Escape');

  const resume = transcript.getByRole('button', { name: 'Resume', exact: true });
  await resume.hover();
  await expect(page.getByRole('tooltip')).toHaveText(
    'Ask the agent to continue from where this run stopped',
  );
  const actions = resume.locator('..');
  await expect(actions.getByRole('button', { name: 'Retry', exact: true })).toBeVisible();

  const fork = actions.getByRole('button', { name: 'Fork from run 1', exact: true });
  await fork.click();
  const dialog = page.getByRole('dialog', { name: 'Fork this task?' });
  await expect(dialog).toContainText('It gets its own copy of the files.');
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(fork).toBeFocused();

  const sent = page.waitForRequest(
    (request) => request.method() === 'POST' && request.url().endsWith('/messages'),
  );
  await resume.click();
  const request = await sent;
  expect(request.postDataJSON()).toMatchObject({
    prompt: 'Continue from where you stopped.',
    require_idle: true,
    expected_latest_job_id: 'stopped',
  });
  expect(request.headers()['idempotency-key']).toBe('resume:v1:thread-source:stopped');
  await expect(page).toHaveURL(/\/followup-1$/);
});

for (const width of [1046, 390]) {
  test(`the card says what a stopped run left, and offers it once, at ${width}px`, async ({
    page,
    request,
  }) => {
    await configure(request, { threadEvents: { source: LEFT, stopped: LEFT } });
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/stopped');
    const transcript = page.getByRole('region', { name: 'Task progress' });
    await expect(transcript).toContainText('2 edits to wordstats.py were saved.');
    const left = transcript.getByRole('region', { name: 'Commands started in the background' });
    await expect(left).toContainText('sleep 90 && echo warmup-done');
    await expect(left).toContainText('It ended when the run was stopped.');
    await expect(transcript.getByRole('button', { name: 'View changes' })).toHaveCount(1);

    // The card's actions fit beside each other or wrap; none runs past its edge.
    const card = (await left.locator('..').boundingBox())!;
    const buttons = left.locator('..').getByRole('button');
    for (const box of await Promise.all((await buttons.all()).map((one) => one.boundingBox()))) {
      expect(box!.x).toBeGreaterThanOrEqual(card.x);
      expect(box!.x + box!.width).toBeLessThanOrEqual(card.x + card.width);
    }

    const terminal = transcript.getByRole('button', { name: 'Open terminal' });
    await expect(terminal).toHaveCount(1);
    await terminal.click();
    if (width === 390) {
      // A phone opens it as a page.
      await expect(page.getByRole('heading', { level: 1, name: 'Terminal' })).toBeVisible();
      return;
    }
    await expect(page.getByRole('tab', { name: 'Terminal' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });
}

test('the command menu keeps the highlighted command in view and the page still', async ({
  page,
}) => {
  // Short enough that the eight commands do not fit above the box.
  await page.setViewportSize({ width: 404, height: 460 });
  await page.goto('/stopped');
  const box = page.getByRole('textbox', { name: 'Add a follow-up' });
  await box.fill('/');
  const menu = page.getByRole('listbox', { name: 'Commands' });
  await expect(menu.getByRole('option')).toHaveText([
    /^Goal/,
    /^Context/,
    /^Stop/,
    /^Retry/,
    /^Fork/,
    /^Model/,
    /^Diff/,
    /^Export/,
  ]);
  const stop = menu.getByRole('option', { name: /^Stop/ });
  await expect(stop).toHaveAttribute('aria-disabled', 'true');
  await expect(stop).toContainText('Nothing is running.');

  await outlineGone(page);
  const before = await scrollPositions(page);
  await box.press('ArrowUp');
  const exportRow = menu.getByRole('option', { name: /^Export/ });
  await expect(exportRow).toHaveAttribute('aria-selected', 'true');
  await expect(box).toHaveAttribute(
    'aria-activedescendant',
    (await exportRow.getAttribute('id')) ?? '',
  );
  const panel = menu.locator('..');
  const scroll = () =>
    panel.evaluate((element) => ({
      top: element.scrollTop,
      end: element.scrollHeight - element.clientHeight,
    }));
  const atLast = await scroll();
  expect(atLast.top).toBeGreaterThan(0);
  expect(Math.abs(atLast.top - atLast.end)).toBeLessThanOrEqual(1);
  const [row, shown] = await Promise.all([exportRow.boundingBox(), panel.boundingBox()]);
  expect(row!.y).toBeGreaterThanOrEqual(shown!.y);
  expect(row!.y + row!.height).toBeLessThanOrEqual(shown!.y + shown!.height + 0.5);
  expect(await scrollPositions(page)).toEqual(before);

  await box.press('ArrowDown');
  await expect(menu.getByRole('option', { name: /^Goal/ })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect((await scroll()).top).toBe(0);
  await expect(panel.getByText('Commands', { exact: true })).toBeInViewport();
  expect(await scrollPositions(page)).toEqual(before);

  await box.fill('/st');
  await expect(menu.getByRole('option')).toHaveText([/^Stop/]);
  await box.press('Enter');
  await expect(menu).toBeHidden();
  // By role: the closed menu's fading copy still shows the command's note.
  await expect(page.getByRole('status').filter({ hasText: 'Nothing is running.' })).toBeVisible();
  await expect(box).toHaveValue('');
  await expect(box).toBeFocused();
});
