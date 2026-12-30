import { type Page } from '@playwright/test';
import { configure, emit, setServiceLoad, state } from './fixture';
import { agentConfig } from './modelConnectionFixtures';
import { settled } from './motion';
import { expect, test } from './network-change';
import { nimboLooks } from './nimboSeen';

// Nimbo stands for the service: it shows the load, and tells of a task that finished meanwhile.

test.afterEach(async ({ request }) => {
  const seen = await state(request);
  expect(seen.unknown).toEqual([]);
  expect(seen.creates).toEqual([]);
});

async function arrive(page: Page) {
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Agent, model and reasoning' })).toBeVisible();
  const nimbo = page.getByRole('button', { name: 'Play with Nimbo' });
  await expect(nimbo).toBeVisible();
  await settled(page.locator('body'));
  return nimbo;
}

test('Nimbo is busy while the service is, and says so once without taking the caret', async ({
  page,
  request,
}) => {
  await setServiceLoad(request, 'busy');
  const nimbo = await arrive(page);
  const prompt = page.getByRole('textbox', { name: 'What shall we build?' });
  await prompt.focus();
  const words = 'Puffing as fast as I can—your task might start a bit slower.';
  await expect(nimbo).toHaveAttribute('data-mood', 'busy');
  const line = page.locator('.ui-nimbo-line');
  await expect(line).toHaveText(words);
  // Read out through the live region that was in the page before the line.
  await expect(page.locator('.ui-nimbo ~ [aria-live="polite"]')).toHaveText(words);
  await expect(prompt).toBeFocused();
  // The line goes at a press, and the mood stays for as long as the load does.
  await line.click();
  await expect(line).toHaveCount(0);
  await expect(prompt).toBeFocused();
  await expect(nimbo).toHaveAttribute('data-mood', 'busy');
});

test('Nimbo juggles while a task runs, and its word that the task is done opens it', async ({
  page,
  request,
}) => {
  const running = { state: 'running', conversation_state: 'running', revision: 2 };
  await configure(request, { changesLive: true, jobs: { source: running } });
  const nimbo = await arrive(page);
  await expect(nimbo.locator('.ui-nimbo-ball')).toHaveCount(1);
  const done = { state: 'succeeded', conversation_state: 'idle', revision: 3 };
  await configure(request, { jobs: { source: done } });
  await expect(async () => {
    const sent = await emit(request, {
      job: 'source',
      changes: [{ event: 'job', data: { id: 'source', thread_id: 'thread-source', ...done } }],
    });
    expect(sent.changeStreams).toBeGreaterThan(0);
  }).toPass();
  const told = page.getByRole('button', {
    name: 'Yay, all done! ‘Source conversation’ is ready for you.',
  });
  await expect(told).toBeVisible();
  await expect(nimbo.locator('.ui-nimbo-ball')).toHaveCount(0);
  await told.click();
  await expect(page).toHaveURL(/\/source$/);
});

/** Codex on its owner's own plan, whose sign-in ends well as soon as it is asked for. */
async function planOnOffer(page: Page) {
  const path = '**/api/v1/agent/subscription-logins';
  let kept: object[] = [];
  await page.route('**/api/v1/agent/config*', (route) =>
    route.fulfill({
      json: agentConfig({
        repos: ['fixture/repository'],
        github_connected: true,
        runtimes: ['codex'],
        kept_sign_in_runtimes: ['codex'],
        subscription_sources: [
          {
            id: 'sub_codex',
            name: 'ChatGPT',
            agent: 'Codex',
            models: ['gpt-6'],
            model_runtimes: { 'gpt-6': ['codex'] },
            model_efforts: {},
          },
        ],
      }),
    }),
  );
  await page.route(path, (route) => route.fulfill({ json: { kept } }));
  await page.route(`${path}/codex/sign-in`, (route) =>
    route.fulfill({
      json: { id: 'one', runtime: 'codex', state: 'running', rows: 24, cols: 80, last_seq: 0 },
    }),
  );
  await page.route(`${path}/codex/sign-in/one/stream*`, (route) =>
    route.fulfill({
      contentType: 'text/event-stream',
      body: `event: exit\ndata: ${JSON.stringify({ seq: 1, exit_code: 0 })}\n\n`,
    }),
  );
  await page.route(`${path}/codex/sign-in/one/complete`, (route) => {
    kept = [{ runtime: 'codex', agent: 'Codex', account: 'ChatGPT' }];
    return route.fulfill({ json: { kept: true } });
  });
}

test('Nimbo tucks a sign-in made in Settings under its scarf, and says once that it is kept', async ({
  page,
}) => {
  await planOnOffer(page);
  const looks = await nimboLooks(page);
  const signIn = async () => {
    await page.goto('/settings/models');
    await page.getByRole('button', { name: /^Sign in/ }).click();
    await expect(page.getByText('Signed in to ChatGPT')).toBeVisible();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    // Within the app, as its owner goes on.
    await page.getByRole('link', { name: 'Back to tasks' }).click();
  };
  await signIn();
  const nimbo = page.getByRole('button', { name: 'Play with Nimbo' });
  const line = page.locator('.ui-nimbo-line');
  await expect(line).toHaveText('Tucked away! Your ChatGPT sign-in is kept, encrypted.');
  await expect(nimbo.locator('.ui-nimbo-keepsake')).toHaveCount(1);
  await expect(nimbo.locator('.ui-nimbo-keepsake')).toHaveCount(0);
  await line.click();

  await page.route('**/api/v1/agent/subscription-logins', (route) =>
    route.fulfill({ json: { kept: [] } }),
  );
  await signIn();
  await expect.poll(looks).toContain('happy');
  await expect(nimbo).toHaveAttribute('data-mood', 'calm');
  await expect(line).toHaveCount(0);
});
