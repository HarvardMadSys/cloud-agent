import { type Route } from '@playwright/test';
import { box, noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

import { chatOnly, connectionList, connectionView, offers } from './modelConnectionFixtures';

test.afterEach(noUnknownCalls);

for (const viewport of [
  { width: 1440, height: 1000 },
  { width: 390, height: 844 },
]) {
  test(`personal connection setup and write-only edit fit ${viewport.width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize(viewport);
    await page.addInitScript(() => {
      localStorage.setItem('agents.locale', 'en');
      localStorage.setItem('agents.theme', 'light');
    });
    let saved: ReturnType<typeof connectionView> | null = null;
    let submitted: Record<string, unknown> | null = null;
    await page.route('**/api/v1/agent/model-connections', async (route) => {
      if (route.request().method() === 'GET') {
        await route.fulfill({ json: connectionList(saved ? [saved] : []) });
        return;
      }
      submitted = route.request().postDataJSON();
      saved = connectionView({
        id: 'mconn_fixture',
        name: String(submitted!.name),
        base_url: String(submitted!.base_url),
        model_status: (submitted!.models as string[]).map(chatOnly),
      });
      await route.fulfill({ status: 201, json: saved });
    });
    await page.route('**/api/v1/agent/model-connections/mconn_fixture', async (route) => {
      submitted = route.request().postDataJSON();
      saved = { ...saved!, ...submitted, updated_at: '2026-10-28' };
      await route.fulfill({ json: saved });
    });
    await page.goto('/settings/models');
    await page.getByRole('button', { name: 'Add connection', exact: true }).click();
    await page.getByLabel('Connection name', { exact: true }).fill('Personal inference');
    await page.getByLabel('Base URL', { exact: true }).fill('https://api.example.com/custom/v1');
    await page.getByLabel('API key', { exact: true }).fill('browser-test-not-a-real-key');
    await page.getByLabel('Model IDs', { exact: true }).fill('fixture-model');
    await page.getByLabel('Model IDs', { exact: true }).press('Enter');
    await expect(page.getByLabel('API key', { exact: true })).toHaveAttribute('type', 'password');
    const section = page.getByRole('region', { name: 'Personal model connections', exact: true });
    await section.scrollIntoViewIfNeeded();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      viewport.width,
    );
    await section.screenshot({
      path: testInfo.outputPath('personal-connection-form.png'),
      animations: 'disabled',
    });
    await section.getByRole('button', { name: 'Verify and save', exact: true }).click();
    await expect(page.getByRole('article', { name: 'Personal inference' })).toBeVisible();
    expect(submitted).toEqual({
      name: 'Personal inference',
      base_url: 'https://api.example.com/custom/v1',
      api_key: 'browser-test-not-a-real-key',
      models: ['fixture-model'],
    });
    await page.getByRole('button', { name: 'Edit', exact: true }).click();
    await expect(page.getByLabel('API key', { exact: true })).toHaveValue('');
    await page.getByLabel('Connection name', { exact: true }).fill('Renamed connection');
    await section.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(page.getByRole('article', { name: 'Renamed connection' })).toBeVisible();
    expect(submitted).toEqual({ name: 'Renamed connection' });
    await section.screenshot({
      path: testInfo.outputPath('personal-connection-saved.png'),
      animations: 'disabled',
    });
  });
}

test('personal connections fold beneath available models and keep a half-filled form', async ({
  page,
}) => {
  await page.addInitScript(() => {
    localStorage.setItem('agents.locale', 'en');
    localStorage.setItem('agents.theme', 'light');
  });
  await page.route('**/api/v1/agent/config', async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: {
        ...(await response.json()),
        model_connections_enabled: true,
        provided_sources: [
          {
            id: 'oconn_fixture',
            name: 'Fixture models',
            models: ['fixture-provided'],
            ...offers({ 'fixture-provided': ['codex'] }),
          },
        ],
      },
    });
  });
  let reads = 0;
  await page.route('**/api/v1/agent/model-connections', async (route) => {
    reads += 1;
    await route.fulfill({ json: connectionList([]) });
  });
  await page.goto('/settings/models');

  await expect(page.getByRole('region', { name: 'Available models', exact: true })).toContainText(
    'fixture-provided',
  );
  const section = page.getByRole('region', { name: 'Personal model connections', exact: true });
  const heading = section.getByRole('button', { name: 'Personal model connections', exact: true });
  const key = page.getByLabel('API key', { exact: true });
  await expect(heading).toHaveAttribute('aria-expanded', 'false');
  // Read once, with the page, and not again when it opens.
  await expect.poll(() => reads).toBe(1);

  await page.getByRole('button', { name: 'Add connection', exact: true }).click();
  await expect(heading).toHaveAttribute('aria-expanded', 'true');
  await key.fill('browser-test-not-a-real-key');

  await heading.click();
  await expect(heading).toHaveAttribute('aria-expanded', 'false');
  await expect(key).toBeHidden();
  await heading.click();
  await expect(key).toBeVisible();
  await expect(key).toHaveValue('browser-test-not-a-real-key');
  expect(reads).toBe(1);

  await heading.click();
  await expect(key).toBeHidden();
  await page.evaluate(() => {
    window.location.hash = '#settings-connections';
  });
  await expect(heading).toHaveAttribute('aria-expanded', 'true');
  await expect(key).toHaveValue('browser-test-not-a-real-key');
});

test('the Models page asks for everything at once, and shows the last lists at once on the next visit', async ({
  page,
}) => {
  const connection = (name: string) => ({
    ...connectionView({
      id: 'mconn_fixture',
      name,
      base_url: 'https://provider.example/v1',
      model_status: [chatOnly('fixture-model')],
      updated_at: name,
    }),
    relayed: true,
  });
  let name = 'Fixture provider';
  const answers: Record<string, (route: Route) => Promise<object>> = {
    config: async (route) => (await route.fetch()).json(),
    'model-connections': async () => connectionList([connection(name)]),
    'kept-models': async () => ({
      offers: [
        {
          connection_id: 'mconn_fixture',
          connection_name: name,
          models: ['kept-model'],
          room: 15,
        },
      ],
    }),
    'subscription-logins': async () => ({
      kept: [{ runtime: 'codex', agent: 'Codex', account: 'ChatGPT' }],
    }),
  };
  // Every read waits here until the test lets it answer.
  let waiting = new Map<string, () => Promise<void>>();
  const hold = (read: string) => async (route: Route) => {
    waiting.set(read, async () => route.fulfill({ json: await answers[read](route) }));
  };
  const answer = async (read: string) => {
    await waiting.get(read)!();
    waiting.delete(read);
  };
  const reads = ['config', 'kept-models', 'model-connections', 'subscription-logins'];
  const menu = page.getByRole('navigation', { name: 'Settings' });
  const card = page.getByRole('article', { name: 'Fixture provider' });
  const offer = page.getByRole('button', { name: 'Add kept-model' });
  const signIns = page.getByRole('region', { name: 'Sign-ins kept for your tasks' });

  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.setViewportSize({ width: 1084, height: 685 });
  await page.goto('/settings/keyboard-shortcuts');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await page.route('**/api/v1/agent/config', hold('config'));
  await page.route('**/api/v1/agent/model-connections', hold('model-connections'));
  await page.route('**/api/v1/agent/model-connections/kept-models', hold('kept-models'));
  await page.route('**/api/v1/agent/subscription-logins', hold('subscription-logins'));

  await menu.getByRole('link', { name: 'Models' }).click();
  // None waits for another's answer.
  await expect.poll(() => [...waiting.keys()].sort()).toEqual(reads);
  await answer('subscription-logins');
  await answer('config');
  await expect(page.getByRole('region', { name: 'Personal model connections' })).toBeVisible();
  await expect(page.getByText('No personal connections yet.')).toHaveCount(0);
  // Drawn when what is above it has its length, so nothing pushes it down.
  await expect(signIns).toHaveCount(0);
  await answer('model-connections');
  await expect(card).toBeVisible();
  await answer('kept-models');
  await expect(offer).toBeVisible();
  await expect(signIns).toBeVisible();

  const [cardAt, signInsAt] = [await box(card), await box(signIns)];
  await menu.getByRole('link', { name: 'Keyboard shortcuts' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Keyboard shortcuts' })).toBeVisible();
  waiting = new Map();
  await menu.getByRole('link', { name: 'Models' }).click();
  await expect(card).toBeVisible();
  await expect(offer).toBeVisible();
  await expect.poll(() => [...waiting.keys()].sort()).toEqual(reads);
  await answer('subscription-logins');
  await expect(signIns).toBeVisible();
  expect((await box(card)).y).toBe(cardAt.y);
  expect((await box(signIns)).y).toBe(signInsAt.y);

  // What changed meanwhile lands behind it.
  name = 'Renamed elsewhere';
  await answer('model-connections');
  await expect(page.getByRole('article', { name: 'Renamed elsewhere' })).toBeVisible();
  await expect(card).toHaveCount(0);
  await answer('kept-models');
  await answer('config');
});

test('what is pressed on the last lists waits for the new ones, and focus survives them', async ({
  page,
}) => {
  const connection = (id: string, name: string, models: string[], updated_at = 'first') =>
    connectionView({
      id,
      name,
      base_url: `https://${id.slice(6)}.example/v1`,
      model_status: models.map(chatOnly),
      updated_at,
    });
  let list = [
    connection('mconn_one', 'One', ['m1', 'm2']),
    connection('mconn_two', 'Two', ['n1']),
    connection('mconn_three', 'Three', ['o1']),
  ];
  let ready = Promise.resolve();
  const sent: { method: string; id: string; body: unknown }[] = [];
  await page.route('**/api/v1/agent/model-connections', async (route) => {
    await ready;
    await route.fulfill({ json: connectionList(list) });
  });
  await page.route('**/api/v1/agent/model-connections/mconn_*', async (route) => {
    const request = route.request();
    const id = request.url().split('/').pop()!;
    sent.push({ method: request.method(), id, body: request.postDataJSON() });
    if (request.method() === 'DELETE') return route.fulfill({ status: 204 });
    const saved = { ...list.find((item) => item.id === id)!, ...request.postDataJSON() };
    return route.fulfill({ json: { ...saved, updated_at: 'saved' } });
  });
  const menu = page.getByRole('navigation', { name: 'Settings' });
  const card = (name: string) => page.getByRole('article', { name, exact: true });
  /** Leaves and comes back, with the list unanswered until the function returned is called. */
  const revisit = async (shown: string) => {
    await menu.getByRole('link', { name: 'Keyboard shortcuts' }).click();
    await expect(page.getByRole('heading', { level: 1, name: 'Keyboard shortcuts' })).toBeVisible();
    let answer!: () => void;
    ready = new Promise((open) => (answer = open));
    await menu.getByRole('link', { name: 'Models' }).click();
    await expect(card(shown)).toBeVisible();
    return answer;
  };
  await page.goto('/settings/models');
  await expect(card('One')).toBeVisible();

  // Another device adds a model to the connection being edited here.
  let answer = await revisit('One');
  await card('One').getByRole('button', { name: 'Edit' }).click();
  await page.getByLabel('Model IDs', { exact: true }).fill('mine');
  await page.getByRole('button', { name: 'Remove m2' }).click();
  list = [connection('mconn_one', 'One', ['m1', 'm2', 'theirs'], 'second'), ...list.slice(1)];
  answer();
  await expect(page.getByRole('list', { name: 'Models to save' })).toContainText('theirs');
  await page.getByRole('button', { name: 'Verify and save' }).click();
  await expect
    .poll(() => sent)
    .toEqual([{ method: 'PATCH', id: 'mconn_one', body: { models: ['m1', 'theirs', 'mine'] } }]);
  await expect(card('One').getByRole('button', { name: 'Edit' })).toBeFocused();

  // And deletes one whose deletion is being confirmed here, already pressed or not.
  for (const [name, next, pressed] of [
    ['Two', 'Three', true],
    ['Three', 'One', false],
  ] as const) {
    sent.length = 0;
    answer = await revisit(name);
    await card(name)
      .getByRole('button', { name: `More actions for ${name}` })
      .click();
    await page.getByRole('menuitem', { name: 'Delete' }).click();
    const confirm = card(name).getByRole('button', { name: 'Confirm' });
    if (pressed) await confirm.click();
    else await confirm.focus();
    list = list.filter((item) => item.name !== name);
    answer();
    await expect(card(name)).toHaveCount(0);
    await expect(page.getByText(`${name} has been deleted.`)).toBeVisible();
    await expect(card(next).getByRole('button', { name: 'Edit' })).toBeFocused();
    expect(sent).toEqual([]);
  }
});
