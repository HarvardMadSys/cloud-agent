import { type Page } from '@playwright/test';
import { chatOnly, connectionList, connectionView } from './modelConnectionFixtures';
import { expect, test } from './network-change';

// The new-models line under New task's box opens a list of the models it
// counts, each with an Add and what adding costs, laid out against the
// composer and keyboard-usable; its link lands on the same models in
// Settings → Models, marked New, below the fold of a folded section.

const LAPTOP = { width: 884, height: 685 };
const PHONE = { width: 404, height: 685 };
const CONNECTION_ID = `mconn_${'f'.repeat(32)}`;
const KEPT = ['kept-a', 'kept-b', 'kept-c'];

/** The owner's connection as Settings → Models reads it, with a few models of its own. */
function saved(models: string[]) {
  return {
    ...connectionView({
      id: CONNECTION_ID,
      name: 'Fixture provider',
      base_url: 'https://provider.example/v1',
      model_status: models.map(chatOnly),
    }),
    relayed: true,
  };
}

test.beforeEach(async ({ page, request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.route('**/api/v1/agent/config', async (route) => {
    const config = await (await route.fetch()).json();
    // Provided models, so Settings folds the owner's connections away.
    await route.fulfill({
      json: {
        ...config,
        kept_models: true,
        provided_sources: [
          {
            id: 'oconn_fixture',
            name: 'Fixture models',
            models: ['fixture-provided'],
            model_runtimes: { 'fixture-provided': ['codex'] },
            model_efforts: {},
          },
        ],
      },
    });
  });
  let listed = ['fixture-model', 'own-1', 'own-2', 'own-3', 'own-4'];
  await page.route('**/api/v1/agent/model-connections/kept-models', (route) =>
    route.fulfill({
      json: {
        offers: [
          {
            connection_id: CONNECTION_ID,
            connection_name: 'Fixture provider',
            models: KEPT.filter((model) => !listed.includes(model)),
            room: 16 - listed.length,
          },
        ],
      },
    }),
  );
  await page.route(`**/api/v1/agent/model-connections/${CONNECTION_ID}/models`, async (route) => {
    const { model } = route.request().postDataJSON() as { model: string };
    listed = [...listed, model];
    await route.fulfill({ json: saved(listed) });
  });
  await page.route('**/api/v1/agent/model-connections', (route) =>
    route.fulfill({ json: connectionList([saved(listed)]) }),
  );
  await page.route('**/api/v1/agent/conversations?*', (route) =>
    route.fulfill({ json: { conversations: [], next_cursor: null } }),
  );
  await page.route('**/api/v1/agent/environment-globals', (route) =>
    route.fulfill({
      json: {
        id: null,
        name: 'Global',
        repo: null,
        revision: 0,
        variables: [],
        setup_script: '',
        start_script: '',
        verify_script: '',
        actions: [],
      },
    }),
  );
});

test.afterEach(async ({ request }) => {
  const state = await (await request.get('/__fixture/state')).json();
  expect(state.unknown).toEqual([]);
  expect(state.creates).toEqual([]);
});

async function arrive(page: Page) {
  await page.goto('/');
  const line = page.getByRole('button', { name: /^3 new models available/ });
  await expect(line).toBeVisible();
  return line;
}

/** The list is inside the window, whole, and no wider than it. */
async function expectInView(page: Page, viewport: { width: number; height: number }) {
  const list = page.getByRole('dialog', { name: 'New models' });
  await expect(list).toBeInViewport({ ratio: 1 });
  const box = (await list.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(viewport.width);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
    viewport.width,
  );
  return list;
}

for (const [name, viewport] of [
  ['a laptop', LAPTOP],
  ['a phone', PHONE],
] as const) {
  test(`the line opens the new models, each with Add and what it costs, on ${name}`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    const line = await arrive(page);
    await line.click();

    const list = await expectInView(page, viewport);
    await expect(line).toHaveAttribute('aria-expanded', 'true');
    for (const model of KEPT) {
      await expect(list.getByRole('button', { name: `Add ${model}`, exact: true })).toBeVisible();
    }
    await expect(list).toContainText('uses one of your hourly checks');
    await expect(list.getByRole('button', { name: 'Add kept-a', exact: true })).toBeFocused();
    await page.screenshot({ path: info.outputPath(`new-models-list-${viewport.width}.png`) });

    await page.keyboard.press('Escape');
    await expect(list).toBeHidden();
    await expect(line).toBeFocused();
  });
}

test('a keyboard opens the list, adds a model, and goes on to the next', async ({ page }) => {
  await page.setViewportSize(LAPTOP);
  const line = await arrive(page);
  await line.focus();
  await page.keyboard.press('Enter');
  const list = page.getByRole('dialog', { name: 'New models' });
  await expect(list.getByRole('button', { name: 'Add kept-a', exact: true })).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(list.getByRole('button', { name: 'Add kept-b', exact: true })).toBeFocused();

  const added = page.waitForRequest(`**/model-connections/${CONNECTION_ID}/models`);
  await page.keyboard.press('Enter');
  expect((await added).postDataJSON()).toEqual({ model: 'kept-b' });
  await expect(list.getByRole('button', { name: /kept-b/ })).toHaveCount(0);
  await expect(list.getByRole('button', { name: 'Add kept-c', exact: true })).toBeFocused();
  await expect(page.getByRole('button', { name: /^2 new models available/ })).toBeVisible();

  // Tab past the list closes it.
  await page.keyboard.press('Tab');
  await expect(list.getByRole('link', { name: 'Open Settings → Models' })).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(list).toBeHidden();
});

for (const [name, viewport] of [
  ['a laptop', LAPTOP],
  ['a phone', PHONE],
] as const) {
  test(`its link lands on the new models in Settings, marked New, on ${name}`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    const line = await arrive(page);
    await line.click();
    await page.getByRole('link', { name: 'Open Settings → Models' }).click();

    await expect(page).toHaveURL(/\/settings\/models#settings-new-models$/);
    const section = page.getByRole('region', { name: 'Personal model connections', exact: true });
    await expect(
      section.getByRole('button', { name: 'Personal model connections', exact: true }),
    ).toHaveAttribute('aria-expanded', 'true');
    const offered = section.getByRole('group', { name: 'Also available on Fixture provider' });
    await expect(offered).toBeInViewport();
    await expect(offered.getByText('New', { exact: true })).toHaveCount(3);
    await expect(offered.getByRole('button', { name: 'Add kept-a', exact: true })).toBeInViewport();
    await page.screenshot({ path: info.outputPath(`new-models-settings-${viewport.width}.png`) });
  });
}

test('a card keeps Delete in its More menu and the reasoning levels behind Details', async ({
  page,
}, info) => {
  await page.setViewportSize(LAPTOP);
  await page.goto('/settings/models#settings-connections');
  const card = page.getByRole('article', { name: 'Fixture provider', exact: true });
  await expect(card).toBeVisible();
  await expect(card.getByRole('button', { name: 'Delete', exact: true })).toHaveCount(0);
  await expect(card.getByText(/^Reasoning levels/)).toHaveCount(0);

  const more = card.getByRole('button', { name: 'More actions for Fixture provider' });
  await more.focus();
  await page.keyboard.press('ArrowDown');
  const remove = card.getByRole('menuitem', { name: 'Delete', exact: true });
  await expect(remove).toBeFocused();
  await expect(remove).toBeInViewport({ ratio: 1 });
  await page.keyboard.press('Escape');
  await expect(remove).toBeHidden();
  await expect(more).toBeFocused();

  const details = card.getByRole('button', { name: 'Details', exact: true });
  await details.click();
  await expect(details).toHaveAttribute('aria-expanded', 'true');
  await expect(card.getByRole('button', { name: 'Refresh reasoning levels' })).toBeVisible();
  await expect(card.getByText(/^The provider does not say which reasoning levels/)).toHaveCount(5);
  await page.screenshot({ path: info.outputPath('connection-card-details.png'), fullPage: true });
});
