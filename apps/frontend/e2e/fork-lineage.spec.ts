import type { Locator } from '@playwright/test';
import { configure, noUnknownCalls, taskHeader } from './fixture';
import { expect, test } from './network-change';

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

test.beforeEach(async ({ request }) => {
  await configure(request, { threadEvents: { source: SOURCE_EVENTS } });
});
test.afterEach(noUnknownCalls);

test('Fork asks first, opens the new task, and the fork shows where it came from', async ({
  page,
}) => {
  await page.goto('/source');
  await page.getByRole('button', { name: 'Task actions', exact: true }).click();
  await page.getByRole('menuitem', { name: 'Fork', exact: true }).click();

  const dialog = page.getByRole('dialog', { name: 'Fork this task?' });
  await expect(dialog).toContainText(
    'It gets its own copy of the files. This task stays as it is.',
  );
  const confirm = dialog.getByRole('button', { name: 'Fork', exact: true });
  await expect(confirm).toBeFocused();
  await confirm.click();

  await expect(page).toHaveURL(/\/fork-1$/);
  await expect(
    page.getByRole('heading', { level: 1, name: 'Source conversation (fork)' }),
  ).toBeVisible();
  await expect(page.getByRole('link', { name: 'Open fork', exact: true })).toBeVisible();
  await expect(
    page.getByRole('link', {
      name: 'Source conversation (fork), a fork of Source conversation',
      exact: true,
    }),
  ).toBeVisible();

  await expect(page.getByRole('note', { name: 'Shared workspace', exact: true })).toHaveCount(0);

  await page.getByRole('button', { name: /^trajectory$/i }).click();
  const divider = page.locator('[data-fork-divider]');
  await expect(divider).toContainText('Forked from “Source conversation”');
  await expect(divider).toContainText('at turn 1');
  const inherited = page.locator('[data-step-key]').filter({ hasText: 'npm test' });
  await expect(inherited).toBeVisible();
  expect(
    await inherited.evaluate(
      (row, line) => Boolean(row.compareDocumentPosition(line!) & Node.DOCUMENT_POSITION_FOLLOWING),
      await divider.elementHandle(),
    ),
  ).toBe(true);
  expect(Number(await inherited.evaluate((row) => getComputedStyle(row).opacity))).toBeLessThan(1);
  await inherited.click();
  await expect(page.locator('#job-inspector-pane')).toContainText('npm test');

  await divider.getByRole('link', { name: 'Open the original task' }).click();
  await expect(page).toHaveURL(/\/source$/);
});

test('a new chat in the same workspace says that both use its files', async ({ page }) => {
  await page.goto('/source');
  await page.getByRole('button', { name: 'Task actions', exact: true }).click();
  const item = page.getByRole('menuitem', { name: 'New chat in this workspace', exact: true });
  // On one line, as the other rows are.
  const fork = page.getByRole('menuitem', { name: 'Fork', exact: true });
  const height = (row: Locator) => row.evaluate((node) => (node as HTMLElement).offsetHeight);
  expect(await height(item)).toBe(await height(fork));
  await item.click();

  const dialog = page.getByRole('dialog', { name: 'Start a new chat in this workspace?' });
  await expect(dialog).toContainText('Both tasks share one workspace');
  await dialog.getByRole('button', { name: 'Start chat', exact: true }).click();

  await expect(page).toHaveURL(/\/fork-1$/);
  await expect(page.getByRole('link', { name: 'Open chat', exact: true })).toBeVisible();
  const badge = page.getByRole('note', { name: 'Shared workspace', exact: true });
  await badge.hover();
  await expect(page.getByRole('tooltip')).toHaveText(
    'This task is a fork of “Source conversation”. Both use the same files and Git repository, so a change in one shows in the other.',
  );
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
  await page.getByText('Three tests fail in the parser.').hover();
  const forkHere = page.getByRole('button', { name: 'Fork from here', exact: true });
  await expect(forkHere).toHaveAttribute('aria-disabled', 'true');
  await forkHere.hover();
  await expect(page.getByRole('tooltip')).toHaveText(reason);
  await forkHere.click({ force: true });
  await expect(page.getByRole('dialog')).toHaveCount(0);

  await page.mouse.move(0, 0);
  await forkHere.focus();
  await page.keyboard.press('Shift+Tab');
  await page.keyboard.press('Tab');
  await expect(forkHere).toBeFocused();
  await expect(page.getByRole('tooltip')).toHaveText(reason);
});

for (const width of [1440, 1280, 1000, 768]) {
  test(`at ${width}px the view tabs are at one height in a fork and in any other task`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width, height: 720 });
    const long =
      'Move the billing exports onto the new queue and retire the old cron jobs this week';
    const repo = 'fixture-owner/fixture-repository';
    const fork = { repo, forked_from_job_id: 'other', fork_anchor_job_id: 'other' };
    const heights: number[] = [];
    for (const fields of [{ repo }, { repo, title: long }, fork, { title: long, ...fork }]) {
      await request.post('/__fixture/reset');
      await configure(request, { jobs: { source: fields } });
      // The fixture's thread does not say where a fork came from.
      await page.route(/\/api\/v1\/agent\/jobs\/source\/thread(\?.*)?$/, async (route) => {
        const response = await route.fetch();
        const source = { job_id: 'other', title: 'Fix the importer that rejects quoted numbers' };
        const forked_from = 'forked_from_job_id' in fields ? source : null;
        await route.fulfill({ response, json: { ...(await response.json()), forked_from } });
      });
      await page.goto('/source');
      const header = taskHeader(page);
      await expect(header).toHaveAttribute('data-rows', 'two');
      if ('forked_from_job_id' in fields) {
        await expect(header.getByRole('note', { name: 'Shared workspace' })).toBeVisible();
        const link = await header.getByText(/^Forked from/).boundingBox();
        expect(link!.width).toBeGreaterThanOrEqual(width < 1280 ? 90 : 150);
      }
      const tabs = page.getByRole('navigation', { name: 'Run views' });
      heights.push((await tabs.boundingBox())!.y);
      await page.unrouteAll();
    }
    expect(heights).toEqual(heights.map(() => heights[0]));
  });
}
