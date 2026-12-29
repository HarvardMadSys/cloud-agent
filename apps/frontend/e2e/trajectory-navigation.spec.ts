import { type Locator, type Page } from '@playwright/test';
import { box, configure, noUnknownCalls } from './fixture';
import { expect, test } from './network-change';
import { answer, attempt, call, text } from './turns';

/** A turn that says `words` and then makes twelve calls. The one at `failing` failed. */
const turn = (
  words: string,
  calls: (index: number) => string,
  failing: { at: number; command: string; output: string },
) => [
  answer(),
  text(words),
  ...Array.from({ length: 12 }, (_, index) =>
    index === failing.at
      ? call('Bash', { command: failing.command }, failing.output, { state: 'failed' })
      : call('Bash', { command: calls(index) }, 'ok'),
  ),
];

const TURNS = [
  attempt(
    turn('Setting up.', (index) => `step ${index}`, {
      at: 3,
      command: 'pip install -e .',
      output: 'ERROR: No matching distribution',
    }),
  ),
  attempt(
    turn('Running the tests.', (index) => `check ${index}`, {
      at: 9,
      command: 'pytest -q',
      output: '1 failed, 41 passed',
    }),
    { attempt_id: 2, job_id: 'other', turn_no: 2 },
  ),
];
/** The number of the span of the call at `index`, after the answer and its words. */
const no = (index: number) => index + 3;

async function expectOnScreen(page: Page, row: Locator) {
  await expect(row).toHaveAttribute('aria-current', 'true');
  await expect
    .poll(async () => {
      const { y, height } = await box(row);
      const header = await box(page.getByTestId('trajectory-overview-toolbar'));
      const composer = await box(page.getByRole('textbox', { name: 'Add a follow-up' }));
      return y >= header.y + header.height - 1 && y + height <= composer.y - 8;
    })
    .toBe(true);
}

const row = (page: Page, key: string) => page.locator(`[data-step-key="${key}"]`);

test.use({ viewport: { width: 1046, height: 1100 } });

test.beforeEach(async ({ request }) => {
  await configure(request, {
    jobs: { other: { thread_id: 'thread-source', turn_no: 2, parent_job_id: 'source' } },
    attempts: TURNS,
  });
});
test.afterEach(noUnknownCalls);

test('a failed step’s row has a red left edge and tint, and Errors keeps only those', async ({
  page,
}) => {
  await page.goto('/source');
  await page
    .getByRole('navigation', { name: 'Run views' })
    .getByRole('button', { name: 'trajectory' })
    .click();
  const failed = row(page, `1:${no(3)}`);
  const passed = row(page, `1:${no(2)}`);

  const edge = await failed.evaluate((element) => getComputedStyle(element).boxShadow);
  expect(edge).toMatch(/rgb\(244, 63, 94\) 3px 0px 0px 0px inset/);
  expect(await passed.evaluate((element) => getComputedStyle(element).boxShadow)).toBe('none');
  expect(await failed.evaluate((element) => getComputedStyle(element).backgroundColor)).not.toBe(
    await passed.evaluate((element) => getComputedStyle(element).backgroundColor),
  );

  await page
    .getByRole('group', { name: 'Show only' })
    .getByRole('button', { name: 'Errors 2' })
    .click();
  await expect(page.locator('[data-step-key]:not([data-context-row])')).toHaveCount(2);
  await expect(page.getByText('2 of 28')).toBeVisible();
});

test('the keys move the selection, keep it above the composer, and put it in the address', async ({
  page,
}) => {
  await page.goto('/source');
  await page
    .getByRole('navigation', { name: 'Run views' })
    .getByRole('button', { name: 'trajectory' })
    .click();
  await expect(page).toHaveURL(/\/other$/);
  await expect(row(page, `2:${no(11)}`)).toBeVisible();

  await page.keyboard.press('e');
  await expectOnScreen(page, row(page, `1:${no(3)}`));
  await expect(page).toHaveURL(/\/other#run-1\/step-1:6$/);

  await page.keyboard.press('e');
  await expectOnScreen(page, row(page, `2:${no(9)}`));
  await expect(page).toHaveURL(/#run-2\/step-2:12$/);

  await page.keyboard.press('j');
  await page.keyboard.press('j');
  await expectOnScreen(page, row(page, `2:${no(11)}`));

  await page.keyboard.press('[');
  await expectOnScreen(page, row(page, 'user:source'));
  await page.keyboard.press('k');
  await expect(row(page, 'user:source')).toHaveAttribute('aria-current', 'true');

  await page.keyboard.press('?');
  const keys = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
  await expect(keys).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(keys).toBeHidden();
  await expect(page.locator('#job-inspector-pane [data-inspector-close]')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.locator('#job-inspector-pane [data-inspector-close]')).toHaveCount(0);
  await expect(page).toHaveURL(/\/other$/);
});

test('a link to a step opens it on screen, from an earlier run’s address too', async ({ page }) => {
  await page.goto('/source#run-2/step-2:12');

  await expect(page).toHaveURL(/\/other#run-2\/step-2:12$/);
  await expect(
    page.locator('#job-inspector-pane').getByRole('heading', { name: 'Bash' }),
  ).toBeVisible();
  await expect(
    page.getByRole('navigation', { name: 'Run views' }).getByRole('button', { name: 'trajectory' }),
  ).toHaveAttribute('aria-current', 'page');
  await expectOnScreen(page, row(page, `2:${no(9)}`));
});

test('a link to a step the task does not have goes from the address, with a note', async ({
  page,
}) => {
  await page.goto('/source#run-1/step-1:99');

  await expect(page.getByText('The linked step is not in this task.')).toBeVisible();
  await expect(page).toHaveURL(/\/other$/);
  await expect(page.locator('#job-inspector-pane [data-inspector-close]')).toHaveCount(0);
  await expect(page.locator('[data-step-key]')).toHaveCount(28);
});
