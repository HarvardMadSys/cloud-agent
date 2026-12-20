import { type Page } from '@playwright/test';
import { expect, test } from './network-change';
import { agentConfig, offers } from './modelConnectionFixtures';

// Automatic prompt optimization in the new-task composer: the draft goes to the selected
// model on its own connection, the answer is offered beside the draft until the
// owner uses it, and nothing is created or sent to an agent by it. Run stays
// enabled throughout and sends the draft in the box.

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
  const rewrite = page.getByRole('button', { name: 'Automatic prompt optimization' });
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

  const preview = page.getByRole('region', { name: 'Optimized prompt' });
  await expect(preview).toHaveText(rewritten);
  await expect(preview).toBeFocused();
  await expect(draft).toHaveValue('add export');
  await expect(run).toBeEnabled();

  await page.getByRole('button', { name: 'Use this' }).click();
  await expect(draft).toHaveValue(rewritten);
  await expect(draft).toBeFocused();
  await expect(page.getByText('Prompt optimized. Review it before sending.')).toBeVisible();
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

test('Run sends the draft as it is while an optimization runs, and the late result is dropped', async ({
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
  await page.getByRole('button', { name: 'Automatic prompt optimization' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Optimizing…' })).toBeVisible();
  await expect(run).toBeEnabled();

  await run.click();
  await expect.poll(() => submitted.length).toBe(1);
  expect(submitted[0]).toMatchObject({ task_prompt: 'add export' });
  answer();
  await expect(page.getByRole('status').filter({ hasText: 'Optimizing…' })).toHaveCount(0);
  await expect(page.getByRole('region', { name: 'Optimized prompt' })).toHaveCount(0);
  await expect(draft).toHaveValue('add export');
});
