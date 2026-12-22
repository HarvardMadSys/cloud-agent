import { type Locator, type Page } from '@playwright/test';
import { settled } from './motion';
import { expect, test } from './network-change';
import { agentConfig, offers } from './modelConnectionFixtures';

// Improve prompt in the new-task composer: the draft goes to the selected
// model on its own connection, the answer is offered beside the draft until the
// owner uses it, and nothing is created or sent to an agent by it. Run stays
// enabled throughout and sends the draft in the box. While a request runs, the
// button shows its progress itself and nothing around it moves.

const connection = `mconn_${'e'.repeat(32)}`;
const model = 'fixture-model';
const rewritten = 'Add a CSV export to the reports page, with a test for an empty report.';

test.beforeEach(async ({ page, request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await page.route('**/api/v1/agent/config', (route) =>
    route.fulfill({
      json: agentConfig({
        repos: ['fixture/repository'],
        runtimes: ['codex'],
        default_model: model,
        default_model_connection_id: connection,
        model_connections_enabled: true,
        model_connections: [
          {
            id: connection,
            name: 'Fixture provider',
            models: [model],
            ...offers({ [model]: ['codex'] }),
          },
        ],
        github_connected: true,
        github_install_url: null,
      }),
    }),
  );
  await page.route('**/api/v1/agent/branches*', (route) =>
    route.fulfill({ json: { branches: ['dev'], default: 'dev' } }),
  );
});

test.afterEach(async ({ request }) => {
  const state = await (await request.get('/__fixture/state')).json();
  expect(state.unknown).toEqual([]);
  expect(state.creates).toEqual([]);
});

/** What Run sent; the browser refuses it, so the fixture creates nothing. */
async function captureRuns(page: Page) {
  const submitted: Record<string, unknown>[] = [];
  await page.route('**/api/v1/agent/jobs', async (route) => {
    if (route.request().method() !== 'POST') return route.continue();
    submitted.push(route.request().postDataJSON());
    await route.fulfill({ status: 422, json: { detail: 'Browser fixture captured the run.' } });
  });
  return submitted;
}

test('a draft is rewritten on the selected connection after its questions are answered, and used only when chosen', async ({
  page,
}) => {
  const sent: Record<string, unknown>[] = [];
  await page.route('**/api/v1/agent/prompts/rewrite', async (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    sent.push(body);
    await route.fulfill({
      json: body.clarify
        ? { kind: 'questions', questions: ['Which format?', 'Which page?'] }
        : { kind: 'prompt', prompt: rewritten },
    });
  });
  const submitted = await captureRuns(page);
  await page.goto('/?repo=fixture%2Frepository');
  const draft = page.locator('#new-task-prompt');
  const run = page.getByRole('button', { name: 'Run', exact: true });
  const rewrite = page.getByRole('button', { name: 'Improve prompt' });
  // Behind Prompt options, as on the task page: the first screen asks nothing of it.
  await expect(rewrite).toBeHidden();
  await page.getByRole('button', { name: 'Prompt options' }).click();
  await expect(rewrite).toBeDisabled();
  await draft.fill('add export');
  await page.getByRole('checkbox', { name: 'Ask clarification questions first' }).check();
  await rewrite.click();

  await page.getByRole('textbox', { name: 'Which format?' }).fill('CSV');
  await page.getByRole('textbox', { name: 'Which page?' }).fill('Reports');
  // The questions wait on the owner; the draft can still be run as it is.
  await expect(run).toBeEnabled();
  await page.getByRole('button', { name: 'Generate prompt' }).click();

  const preview = page.getByRole('region', { name: 'Improved prompt' });
  await expect(preview).toHaveText(rewritten);
  await expect(preview).toBeFocused();
  await expect(draft).toHaveValue('add export');
  await expect(run).toBeEnabled();

  await page.getByRole('button', { name: 'Use this' }).click();
  await expect(draft).toHaveValue(rewritten);
  await expect(draft).toBeFocused();
  await expect(page.getByText('Prompt improved. Review it before sending.')).toBeVisible();
  await page.getByRole('button', { name: 'Revert' }).click();
  await expect(draft).toHaveValue('add export');
  await expect(page.getByRole('button', { name: 'Revert' })).toHaveCount(0);
  expect(submitted).toEqual([]);
  expect(sent).toEqual([
    { prompt: 'add export', model, model_connection_id: connection, clarify: true },
    {
      prompt: 'add export',
      model,
      model_connection_id: connection,
      clarify: false,
      answers: [
        { question: 'Which format?', answer: 'CSV' },
        { question: 'Which page?', answer: 'Reports' },
      ],
    },
  ]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
    await page.evaluate(() => window.innerWidth),
  );
});

test('Run sends the draft as it is while a request runs, and the late result is dropped', async ({
  page,
}) => {
  let answer!: () => void;
  const answered = new Promise<void>((resolve) => (answer = resolve));
  await page.route('**/api/v1/agent/prompts/rewrite', async (route) => {
    await answered;
    // Run aborted the request, so the browser may no longer take an answer.
    await route.fulfill({ json: { kind: 'prompt', prompt: rewritten } }).catch(() => {});
  });
  const submitted = await captureRuns(page);
  await page.goto('/?repo=fixture%2Frepository');
  const draft = page.locator('#new-task-prompt');
  const run = page.getByRole('button', { name: 'Run', exact: true });
  await draft.fill('add export');
  await page.getByRole('button', { name: 'Prompt options' }).click();
  await page.getByRole('button', { name: 'Improve prompt' }).click();
  await expect(page.getByRole('button', { name: 'Improving…' })).toBeVisible();
  await expect(page.getByRole('status').filter({ hasText: 'Improving…' })).toHaveCount(1);
  await expect(run).toBeEnabled();

  await run.click();
  await expect.poll(() => submitted.length).toBe(1);
  expect(submitted[0]).toMatchObject({ task_prompt: 'add export' });
  answer();
  await expect(page.getByRole('status').filter({ hasText: 'Improving…' })).toHaveCount(0);
  await expect(page.getByRole('region', { name: 'Improved prompt' })).toHaveCount(0);
  await expect(draft).toHaveValue('add export');
});

/** Where the controls around Improve prompt are, and where Run is below them. */
async function layout(page: Page, trigger: Locator) {
  const box = async (locator: Locator) => {
    const found = await locator.boundingBox();
    expect(found).not.toBeNull();
    return found!;
  };
  return {
    trigger: await box(trigger),
    clarify: await box(page.getByRole('checkbox', { name: 'Ask clarification questions first' })),
    run: await box(page.getByRole('button', { name: 'Run', exact: true })),
  };
}

for (const [clarify, width] of [
  [false, undefined],
  [true, undefined],
  [false, 320],
  [true, 320],
] as const) {
  const working = clarify ? 'Preparing questions…' : 'Improving…';
  const at = width ? ` at ${width}px wide` : '';
  test(`shows ${working} inside the button, and nothing around it moves${at}`, async ({ page }) => {
    if (width) await page.setViewportSize({ width, height: 700 });
    let answer!: () => void;
    const answered = new Promise<void>((resolve) => (answer = resolve));
    await page.route('**/api/v1/agent/prompts/rewrite', async (route) => {
      await answered;
      // Cancel aborted the request, so the browser may no longer take an answer.
      await route.fulfill({ json: { kind: 'prompt', prompt: rewritten } }).catch(() => {});
    });
    await page.goto('/?repo=fixture%2Frepository');
    await page.locator('#new-task-prompt').fill('add export');
    await page.getByRole('button', { name: 'Prompt options' }).click();
    if (clarify) {
      await page.getByRole('checkbox', { name: 'Ask clarification questions first' }).check();
    }
    const trigger = page.getByRole('button', { name: 'Improve prompt' });
    await expect(trigger).toBeEnabled();
    // The options popover grows as it opens, and the checkbox in it with it.
    await settled(page.locator('body'));
    const before = await layout(page, trigger);

    await trigger.click();
    const busy = page.getByRole('button', { name: working });
    await expect(busy).toBeDisabled();
    await expect(busy).toHaveAttribute('aria-busy', 'true');
    // The words a screen reader hears are not drawn a second time.
    const status = page.getByRole('status').filter({ hasText: working });
    await expect(status).toHaveCount(1);
    await expect(status).toHaveCSS('position', 'absolute');
    const cancel = page.getByRole('button', { name: 'Cancel' });
    await expect(cancel).toBeVisible();
    // The button keeps its width, the checkbox its place, and Run below its
    // height, even with Cancel added to the row.
    await settled(page.locator('body'));
    expect(await layout(page, busy)).toEqual(before);

    await cancel.click();
    await expect(trigger).toBeEnabled();
    await settled(page.locator('body'));
    expect(await layout(page, trigger)).toEqual(before);
    answer();
  });
}
