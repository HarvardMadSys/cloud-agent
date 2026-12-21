import { type APIRequestContext } from '@playwright/test';
import { expect, test } from './network-change';

// Forking from the task page in a browser: the page's own confirmation, the
// toast that links to the new task, the new task in the list without a
// reload, the fork's Shared workspace badge, and its trajectory, which starts
// with the steps it inherited. Tooltips and focus need a real browser.

function stored(id: number, eventType: string, payload: Record<string, unknown>) {
  return {
    id,
    attempt_id: 1,
    seq: id,
    event_type: eventType,
    payload,
    created_at: `2026-12-01T00:00:0${id}Z`,
    job_id: 'source',
    turn_no: 1,
  };
}

const SOURCE_EVENTS = [
  stored(1, 'tool_use', { id: 't1', name: 'Bash', input: { command: 'npm test' } }),
  stored(2, 'tool_result', { tool_use_id: 't1', content: '3 failed' }),
  stored(3, 'message', { text: 'Three tests fail in the parser.' }),
];

async function configure(request: APIRequestContext, settings: Record<string, unknown>) {
  expect((await request.post('/__fixture/config', { data: settings })).ok()).toBe(true);
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await configure(request, { threadEvents: { source: SOURCE_EVENTS } });
});
test.afterEach(async ({ request }) => {
  expect((await (await request.get('/__fixture/state')).json()).unknown).toEqual([]);
});

test('Fork asks first, opens the new task, and the fork shows where it came from', async ({
  page,
}) => {
  await page.goto('/source');
  await page.getByRole('button', { name: 'Task actions', exact: true }).click();
  await page.getByRole('menuitem', { name: 'Fork', exact: true }).click();

  const dialog = page.getByRole('dialog', { name: 'Fork this task?' });
  await expect(dialog).toContainText('Both tasks share one workspace');
  const confirm = dialog.getByRole('button', { name: 'Fork', exact: true });
  await expect(confirm).toBeFocused();
  await confirm.click();

  await expect(page).toHaveURL(/\/fork-1$/);
  await expect(
    page.getByRole('heading', { level: 1, name: 'Source conversation (fork)' }),
  ).toBeVisible();
  await expect(page.getByRole('link', { name: 'Open fork', exact: true })).toBeVisible();
  // The task list shows the new task without a reload.
  await expect(
    page.getByRole('link', { name: 'Source conversation (fork)', exact: true }),
  ).toBeVisible();

  const badge = page.getByRole('note', { name: 'Shared workspace', exact: true });
  await badge.hover();
  await expect(page.getByRole('tooltip')).toHaveText(
    'This task is a fork of “Source conversation”. Both use the same files and Git repository, so a change in one shows in the other.',
  );

  // The view's label is drawn capitalized.
  await page.getByRole('button', { name: /^trajectory$/i }).click();
  const divider = page.locator('[data-fork-divider]');
  await expect(divider).toContainText('Forked from “Source conversation”');
  await expect(divider).toContainText('at turn 1');
  await expect(divider).toContainText('The steps above are that task’s, up to the fork.');
  // The inherited steps are above the divider, faded.
  const inherited = page.locator('[data-step-key]').filter({ hasText: 'npm test' });
  await expect(inherited).toBeVisible();
  expect(
    await inherited.evaluate(
      (row, line) => Boolean(row.compareDocumentPosition(line!) & Node.DOCUMENT_POSITION_FOLLOWING),
      await divider.elementHandle(),
    ),
  ).toBe(true);
  expect(Number(await inherited.evaluate((row) => getComputedStyle(row).opacity))).toBeLessThan(1);
  // An inherited step opens in the step inspector like any other.
  await inherited.click();
  await expect(page.locator('#job-inspector-pane')).toContainText('npm test');

  await divider.getByRole('link', { name: 'Open the original task' }).click();
  await expect(page).toHaveURL(/\/source$/);
});

test('a Fork that cannot fork stays in the menu and says why', async ({ page, request }) => {
  await configure(request, {
    jobs: {
      source: { native_fork_available: false, native_fork_unavailable: 'subscription' },
    },
  });
  await page.goto('/source');
  await page.getByRole('button', { name: 'Task actions', exact: true }).click();
  const fork = page.getByRole('menuitem', { name: 'Fork', exact: true });
  await expect(fork).toHaveAttribute('aria-disabled', 'true');
  await fork.hover();
  await expect(page.getByRole('tooltip')).toHaveText(
    'A run on your own subscription cannot be forked yet.',
  );
  // Playwright waits for an enabled control; the owner can still press it.
  await fork.click({ force: true });
  await expect(page.getByRole('dialog')).toHaveCount(0);

  // The keyboard reaches it too, and focus shows the reason.
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Task actions', exact: true }).press('Enter');
  for (let step = 0; step < 6; step += 1) {
    if (await fork.evaluate((item) => item === document.activeElement)) break;
    await page.keyboard.press('ArrowDown');
  }
  await expect(fork).toBeFocused();
  await expect(page.getByRole('tooltip')).toHaveText(
    'A run on your own subscription cannot be forked yet.',
  );
});

test('Fork from here stays on the reply and says why while a fork is being made', async ({
  page,
  request,
}) => {
  await configure(request, {
    jobs: { source: { native_fork_available: false, native_fork_unavailable: 'forking' } },
  });
  await page.goto('/source');
  const reason = 'A fork of this task is being created. Wait for it to finish.';
  // A reply's actions show on hover.
  await page.getByText('Three tests fail in the parser.').hover();
  const forkHere = page.getByRole('button', { name: 'Fork from here', exact: true });
  await expect(forkHere).toHaveAttribute('aria-disabled', 'true');
  await forkHere.hover();
  await expect(page.getByRole('tooltip')).toHaveText(reason);
  await forkHere.click({ force: true });
  await expect(page.getByRole('dialog')).toHaveCount(0);

  // Keyboard focus shows the reason too: arrive with Tab from the control before it.
  await page.mouse.move(0, 0);
  await forkHere.focus();
  await page.keyboard.press('Shift+Tab');
  await page.keyboard.press('Tab');
  await expect(forkHere).toBeFocused();
  await expect(page.getByRole('tooltip')).toHaveText(reason);
});
