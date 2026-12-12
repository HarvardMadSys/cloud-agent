import { expect, test } from './network-change';
import { agentConfig, offers } from './modelConnectionFixtures';

// Automatic prompt optimization in the new-task composer: the draft goes to the selected
// model on its own connection, the answer replaces the draft for review, and
// nothing is created or sent to an agent.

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

test('a draft is rewritten on the selected connection after its questions are answered', async ({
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
  await page.goto('/');
  const draft = page.locator('#new-task-prompt');
  const rewrite = page.getByRole('button', { name: 'Automatic prompt optimization' });
  await expect(rewrite).toBeDisabled();
  await draft.fill('add export');
  await page.getByRole('checkbox', { name: 'Ask clarification questions first' }).check();
  await rewrite.click();

  await page.getByRole('textbox', { name: 'Which format?' }).fill('CSV');
  await page.getByRole('textbox', { name: 'Which page?' }).fill('Reports');
  await expect(page.getByRole('button', { name: 'Run', exact: true })).toBeDisabled();
  await page.getByRole('button', { name: 'Generate prompt' }).click();

  await expect(draft).toHaveValue(rewritten);
  await expect(page.getByText('Prompt optimized. Review it before sending.')).toBeVisible();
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
