import type { APIRequestContext, Page } from '@playwright/test';
import { configure, noUnknownCalls } from './fixture';
import { agentConfig, offers } from './modelConnectionFixtures';
import { expect, test } from './network-change';

const CONNECTION = `mconn_${'d'.repeat(32)}`;
const MODELS = ['model-large', 'model-small'];

test.afterEach(noUnknownCalls);

/** The running task `source` on `model-large`, beside a message route that knows a repeat. */
async function openTask(page: Page, request: APIRequestContext) {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await configure(request, {
    jobs: {
      source: {
        state: 'running',
        conversation_state: 'running',
        model: 'model-large',
        model_connection_id: CONNECTION,
      },
    },
  });
  await page.route('**/api/v1/agent/config', (route) =>
    route.fulfill({
      json: agentConfig({
        repos: ['fixture/repository'],
        runtimes: ['codex'],
        default_model: 'model-large',
        default_model_connection_id: CONNECTION,
        model_connections_enabled: true,
        model_connections: [
          {
            id: CONNECTION,
            name: 'Fixture provider',
            models: MODELS,
            ...offers(Object.fromEntries(MODELS.map((model) => [model, ['codex']]))),
          },
        ],
        github_connected: true,
        github_install_url: null,
      }),
    }),
  );
  const taken = new Map<string, Record<string, unknown>>();
  const server = { taken, loseAnswer: false };
  const message = (key: string) => ({
    id: `apmsg_${key}`,
    thread_id: 'thread-source',
    position: [...taken.keys()].indexOf(key) + 1,
    state: 'queued',
    revision: 1,
    attachments: [],
    skill_ids: null,
    last_error: null,
    ...taken.get(key),
  });
  await page.route('**/api/v1/agent/threads/thread-source/messages', async (route) => {
    if (route.request().method() === 'POST') {
      const key = (await route.request().headerValue('Idempotency-Key'))!;
      const body = route.request().postDataJSON();
      if (!taken.has(key)) taken.set(key, body);
      if (server.loseAnswer) return route.abort();
      if (JSON.stringify(taken.get(key)) !== JSON.stringify(body)) {
        const made = { pending: message(key), job: null };
        const error = { type: 'idempotency_conflict', message: 'other content', made };
        return route.fulfill({ status: 409, json: { detail: { error } } });
      }
      return route.fulfill({ status: 201, json: { pending: message(key), job: null } });
    }
    return route.fulfill({
      json: {
        thread_id: 'thread-source',
        pending_messages: [...taken.keys()].map(message),
        queue_paused_reason: null,
        latest_job_id: 'source',
        latest_turn_no: 1,
        latest_job_state: 'running',
        mid_turn_input_supported: true,
      },
    });
  });
  await page.goto('/source');
  const model = page.getByRole('button', { name: 'Model for this run' });
  await expect(model).toHaveAccessibleDescription('model-large');
  return {
    server,
    model,
    box: page.getByRole('textbox', { name: 'Add a follow-up' }),
    tray: page.getByRole('region', { name: 'Queued messages' }),
    pick: async (name: string) => {
      await model.click();
      await page.getByRole('option', { name }).click();
    },
  };
}

const SENT_WITH = { model_connection_id: CONNECTION, reasoning_effort: 'auto' };

test('a message queued behind one on another model is sent with the model the composer shows', async ({
  page,
  request,
}) => {
  const { server, model, box, tray, pick } = await openTask(page, request);
  await pick('model-small');
  await box.fill('Quick one');
  await box.press('Enter');
  await expect(tray.getByText('Quick one')).toBeVisible();

  // After a reload the composer shows the running turn's model again.
  await page.reload();
  await expect(model).toHaveAccessibleDescription('model-large');
  await expect(tray.getByText('Quick one')).toBeVisible();
  await box.fill('Hard one');
  await box.press('Enter');
  await expect(tray.getByText('Hard one')).toBeVisible();

  expect([...server.taken.values()]).toEqual([
    { prompt: 'Quick one', model: 'model-small', ...SENT_WITH },
    { prompt: 'Hard one', model: 'model-large', ...SENT_WITH },
  ]);
});

test('a message whose answer was lost is named, not sent twice, after a reload that drops its model', async ({
  page,
  request,
}) => {
  const { server, model, box, tray, pick } = await openTask(page, request);
  await pick('model-small');
  server.loseAnswer = true;
  await box.fill('Quick one');
  await box.press('Enter');
  await expect.poll(() => server.taken.size).toBe(1);
  await expect(box).toHaveValue('Quick one');

  await page.reload();
  server.loseAnswer = false;
  await expect(model).toHaveAccessibleDescription('model-large');
  await expect(box).toHaveValue('Quick one');
  await box.press('Enter');
  await expect(page.getByText('had already arrived and runs on model-small')).toBeVisible();
  await expect(box).toHaveValue('Quick one');
  await expect(tray.getByText('Quick one')).toHaveCount(1);
  expect([...server.taken.values()]).toEqual([
    { prompt: 'Quick one', model: 'model-small', ...SENT_WITH },
  ]);
});
