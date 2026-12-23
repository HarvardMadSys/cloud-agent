import { type Page, type Route } from '@playwright/test';
import { box, noUnknownCalls } from './fixture';
import { settled } from './motion';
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
  // Every read waits here until the test lets it answer. Settings reads ahead as it opens, so the
  // page's own read of the same list may come beside one already here, or after its answer.
  const waiting = new Map<string, (() => Promise<void>)[]>();
  const answered = new Set<string>();
  const hold = (read: string) => async (route: Route) => {
    const fulfill = async () => route.fulfill({ json: await answers[read](route) });
    if (answered.has(read)) return fulfill();
    waiting.set(read, [...(waiting.get(read) ?? []), fulfill]);
  };
  const answer = async (read: string) => {
    answered.add(read);
    await Promise.all(waiting.get(read)!.map((fulfill) => fulfill()));
    waiting.delete(read);
  };
  const reads = ['config', 'kept-models', 'model-connections', 'subscription-logins'];
  const menu = page.getByRole('navigation', { name: 'Settings' });
  const card = page.getByRole('article', { name: 'Fixture provider' });
  const offer = page.getByRole('button', { name: 'Add kept-model' });
  const signIns = page.getByRole('region', { name: 'Sign-ins kept for your tasks' });

  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.setViewportSize({ width: 1084, height: 685 });
  await page.route('**/api/v1/agent/config', hold('config'));
  await page.route('**/api/v1/agent/model-connections', hold('model-connections'));
  await page.route('**/api/v1/agent/model-connections/kept-models', hold('kept-models'));
  await page.route('**/api/v1/agent/subscription-logins', hold('subscription-logins'));
  await page.goto('/settings/keyboard-shortcuts');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();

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
  answered.clear();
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

const listed = (id: string, name: string, models: string[], updated_at = 'first') =>
  connectionView({
    id,
    name,
    base_url: `https://${id.slice(6)}.example/v1`,
    model_status: models.map(chatOnly),
    updated_at,
  });

/** Settings > Models with three connections, opened again and again with its last list shown. */
async function lastLists(page: Page) {
  const server = {
    list: [
      listed('mconn_one', 'One', ['m1', 'm2']),
      listed('mconn_two', 'Two', ['n1']),
      listed('mconn_three', 'Three', ['o1']),
    ],
    sent: [] as { method: string; id: string; body: unknown }[],
  };
  let ready = Promise.resolve();
  await page.route('**/api/v1/agent/model-connections', async (route) => {
    await ready;
    await route.fulfill({ json: connectionList(server.list) });
  });
  await page.route('**/api/v1/agent/model-connections/mconn_*', async (route) => {
    const request = route.request();
    const id = request.url().split('/').pop()!;
    server.sent.push({ method: request.method(), id, body: request.postDataJSON() });
    if (request.method() === 'DELETE') {
      server.list = server.list.filter((item) => item.id !== id);
      return route.fulfill({ status: 204 });
    }
    const saved = { ...server.list.find((item) => item.id === id)!, ...request.postDataJSON() };
    return route.fulfill({ json: { ...saved, updated_at: 'saved' } });
  });
  const menu = page.getByRole('navigation', { name: 'Settings' });
  const card = (name: string) => page.getByRole('article', { name, exact: true });
  const leave = async () => {
    await menu.getByRole('link', { name: 'Keyboard shortcuts' }).click();
    await expect(page.getByRole('heading', { level: 1, name: 'Keyboard shortcuts' })).toBeVisible();
  };
  const open = async (shown: string) => {
    await menu.getByRole('link', { name: 'Models' }).click();
    await expect(card(shown)).toBeVisible();
  };
  /** Leaves and comes back, with the list unanswered until the function returned is called. */
  const revisit = async (shown: string) => {
    await leave();
    let answer!: () => void;
    ready = new Promise((open) => (answer = open));
    await open(shown);
    return answer;
  };
  /** The button that confirms deleting a connection. */
  const confirmDelete = async (name: string) => {
    await card(name)
      .getByRole('button', { name: `More actions for ${name}` })
      .click();
    await page.getByRole('menuitem', { name: 'Delete' }).click();
    return card(name).getByRole('button', { name: 'Confirm' });
  };
  await page.goto('/settings/models');
  await expect(card('One')).toBeVisible();
  return { server, card, leave, open, revisit, confirmDelete };
}

test('what is pressed on the last lists waits for the new ones, and focus survives them', async ({
  page,
}) => {
  const { server, card, revisit, confirmDelete } = await lastLists(page);

  // Another device adds a model to the connection being edited here.
  let answer = await revisit('One');
  await card('One').getByRole('button', { name: 'Edit' }).click();
  await page.getByLabel('Model IDs', { exact: true }).fill('mine');
  await page.getByRole('button', { name: 'Remove m2' }).click();
  server.list[0] = listed('mconn_one', 'One', ['m1', 'm2', 'theirs'], 'second');
  answer();
  await expect(page.getByRole('list', { name: 'Models to save' })).toContainText('theirs');
  await page.getByRole('button', { name: 'Verify and save' }).click();
  await expect
    .poll(() => server.sent)
    .toEqual([{ method: 'PATCH', id: 'mconn_one', body: { models: ['m1', 'theirs', 'mine'] } }]);
  await expect(card('One').getByRole('button', { name: 'Edit' })).toBeFocused();

  // And deletes one whose deletion is being confirmed here, already pressed or not.
  for (const [name, next, pressed] of [
    ['Two', 'Three', true],
    ['Three', 'One', false],
  ] as const) {
    server.sent = [];
    answer = await revisit(name);
    const confirm = await confirmDelete(name);
    if (pressed) await confirm.click();
    else await confirm.focus();
    server.list = server.list.filter((item) => item.name !== name);
    answer();
    await expect(card(name)).toHaveCount(0);
    await expect(page.getByText(`${name} has been deleted.`)).toBeVisible();
    await expect(card(next).getByRole('button', { name: 'Edit' })).toBeFocused();
    expect(server.sent).toEqual([]);
  }
});

test('a press on the last list is sent after the page is left, and never to a version not seen', async ({
  page,
}) => {
  const { server, card, leave, open, revisit, confirmDelete } = await lastLists(page);
  const deleted = (id: string) => [{ method: 'DELETE', id, body: null }];

  let answer = await revisit('Two');
  await (await confirmDelete('Two')).click();
  await leave();
  expect(server.sent).toEqual([]);
  answer();
  await expect.poll(() => server.sent).toEqual(deleted('mconn_two'));
  await open('One');
  await expect(card('Two')).toHaveCount(0);

  // Another device changes the connection whose deletion waits.
  server.sent = [];
  answer = await revisit('One');
  const confirm = await confirmDelete('One');
  await confirm.click();
  server.list[0] = listed('mconn_one', 'One', ['m1', 'm2', 'theirs'], 'second');
  answer();
  await expect(card('One')).toContainText('theirs');
  await expect(card('One').getByRole('alert')).toContainText('nothing was done');
  await expect(confirm).toBeFocused();
  expect(server.sent).toEqual([]);
  await confirm.click();
  await expect(card('One')).toHaveCount(0);
  expect(server.sent).toEqual(deleted('mconn_one'));
});

for (const width of [1440, 390]) {
  test(`a key typed for a Base URL that changed is asked for again in place at ${width}px`, async ({
    page,
  }) => {
    const { server, card, revisit } = await lastLists(page);
    const answer = await revisit('One');
    await page.setViewportSize({ width, height: 900 });
    await card('One').getByRole('button', { name: 'Edit' }).click();
    const key = page.getByLabel('API key', { exact: true });
    await key.fill('browser-test-not-a-real-key');
    const models = page.getByLabel('Model IDs', { exact: true });
    // The form slides into place, its rows not quite in step.
    const below = async () => {
      await settled(page.locator('body'));
      return Math.round((await box(models)).y - (await box(key)).y);
    };
    const before = await below();
    server.list[0] = {
      ...server.list[0],
      base_url: 'https://moved.example/v1',
      updated_at: 'moved',
    };
    answer();
    await expect(page.getByText('Type the key for this Base URL')).toBeVisible();
    await expect(key).toHaveValue('');
    expect(await below()).toBe(before);

    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(page.locator('form').getByRole('alert')).toContainText('highlighted fields');
    await expect(key).toBeVisible();
    expect(server.sent).toEqual([]);
  });
}
