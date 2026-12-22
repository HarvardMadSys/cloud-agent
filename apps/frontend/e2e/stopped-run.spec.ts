import { type APIRequestContext, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// A run the owner stopped, in a browser: its card's Resume, Retry and Fork
// from the run before it, and the follow-up box's commands. Tooltips, focus
// after the Fork dialog and the command menu's own scrolling need a real browser.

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

const EVENTS = [
  stored(1, 'source', 1, 'message', { text: 'The parser is fixed.' }),
  stored(2, 'stopped', 2, 'tool_use', { id: 't1', name: 'Bash', input: { command: 'npm test' } }),
];

async function configure(request: APIRequestContext, settings: Record<string, unknown>) {
  expect((await request.post('/__fixture/config', { data: settings })).ok()).toBe(true);
}

/** Every scroll position on the page but the command menu's own. */
function scrollPositions(page: Page) {
  return page.evaluate(() => {
    const menu = document.querySelector('[role="listbox"]')?.parentElement;
    return [...document.querySelectorAll<HTMLElement>('*')]
      .filter((element) => element !== menu)
      .map((element) => element.scrollTop)
      .concat(window.scrollY);
  });
}

test.beforeEach(async ({ request, page }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  // The conversation's second run, which the owner stopped during its first call.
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
test.afterEach(async ({ request }) => {
  expect((await (await request.get('/__fixture/state')).json()).unknown).toEqual([]);
});

test('a stopped run offers Resume, Retry and a fork from the run before it', async ({ page }) => {
  await page.setViewportSize({ width: 1046, height: 685 });
  await page.goto('/stopped');
  const transcript = page.getByRole('region', { name: 'Task progress' });
  await expect(transcript.getByText('Run stopped', { exact: true })).toBeVisible();
  await expect(transcript).toContainText(
    'View changes shows every change in this task’s workspace, not only this run’s.',
  );

  const resume = transcript.getByRole('button', { name: 'Resume', exact: true });
  await resume.hover();
  await expect(page.getByRole('tooltip')).toHaveText(
    'Ask the agent to continue from where this run stopped',
  );
  // The run's own Retry, beside Resume; the attempt line above has another.
  const actions = resume.locator('..');
  await expect(actions.getByRole('button', { name: 'Retry', exact: true })).toBeVisible();

  // The fork goes through the page's one Fork confirmation, and closing it
  // puts focus back on the button that opened it.
  const fork = actions.getByRole('button', { name: 'Fork from run 1', exact: true });
  await fork.click();
  const dialog = page.getByRole('dialog', { name: 'Fork this task?' });
  await expect(dialog).toContainText('Both tasks share one workspace');
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(fork).toBeFocused();

  // Resume sends by itself, bound to this run, and the page moves to the new run.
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

test('the command menu keeps the highlighted command in view and the page still', async ({
  page,
}) => {
  // Short enough that the eight commands do not fit above the box.
  await page.setViewportSize({ width: 404, height: 540 });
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
  // Nothing runs, so Stop is listed with the reason in place of its line.
  const stop = menu.getByRole('option', { name: /^Stop/ });
  await expect(stop).toHaveAttribute('aria-disabled', 'true');
  await expect(stop).toContainText('Nothing is running.');

  // Up from the first row is the last. Only the menu scrolls to show it.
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
  // The last row keeps the menu's padding below it: the menu is at its end.
  const atLast = await scroll();
  expect(atLast.top).toBeGreaterThan(0);
  expect(Math.abs(atLast.top - atLast.end)).toBeLessThanOrEqual(1);
  const [row, shown] = await Promise.all([exportRow.boundingBox(), panel.boundingBox()]);
  expect(row!.y).toBeGreaterThanOrEqual(shown!.y);
  expect(row!.y + row!.height).toBeLessThanOrEqual(shown!.y + shown!.height + 0.5);
  expect(await scrollPositions(page)).toEqual(before);

  // Down from the last row is the first, and the heading comes back with it.
  await box.press('ArrowDown');
  await expect(menu.getByRole('option', { name: /^Goal/ })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect((await scroll()).top).toBe(0);
  await expect(panel.getByText('Commands', { exact: true })).toBeInViewport();
  expect(await scrollPositions(page)).toEqual(before);

  // Choosing Stop says why under the box, and sends nothing.
  await box.fill('/st');
  await expect(menu.getByRole('option')).toHaveText([/^Stop/]);
  await box.press('Enter');
  await expect(menu).toBeHidden();
  // By role: the closed menu's fading copy still shows the command's note.
  await expect(page.getByRole('status').filter({ hasText: 'Nothing is running.' })).toBeVisible();
  await expect(box).toHaveValue('');
  await expect(box).toBeFocused();
});
