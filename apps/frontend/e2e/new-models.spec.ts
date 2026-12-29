import { type Page } from '@playwright/test';
import { holdParts } from './buildParts';
import { chatOnly, connectionList, connectionView } from './modelConnectionFixtures';
import { state } from './fixture';
import { expect, test } from './network-change';

const LAPTOP = { width: 884, height: 685 };
const PHONE = { width: 404, height: 685 };
const CONNECTION_ID = `mconn_${'f'.repeat(32)}`;
const KEPT = ['kept-a', 'kept-b', 'kept-c'];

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

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.route('**/api/v1/agent/config', async (route) => {
    const config = await (await route.fetch()).json();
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
  const seen = await state(request);
  expect(seen.unknown).toEqual([]);
  expect(seen.creates).toEqual([]);
});

const CHIP = 'Agent, model and reasoning';

async function arrive(page: Page) {
  await page.goto('/');
  const chip = page.getByRole('button', { name: CHIP });
  await expect(chip).toHaveAccessibleDescription(/ \d+ new models available$/);
  await expect(chip.locator('[data-new-models]')).toBeVisible();
  return chip;
}

async function seeEach(page: Page, models: readonly string[]) {
  const section = page.getByRole('dialog', { name: CHIP }).getByRole('region', {
    name: 'New models',
  });
  for (const model of models) {
    await section
      .getByRole('button', { name: `Add ${model}`, exact: true })
      .scrollIntoViewIfNeeded();
  }
}

async function expectInView(page: Page, viewport: { width: number; height: number }) {
  const panel = page.getByRole('dialog', { name: CHIP });
  await expect(panel).toBeInViewport({ ratio: 1 });
  const box = (await panel.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(viewport.width);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
    viewport.width,
  );
  return panel;
}

for (const [name, viewport] of [
  ['a laptop', LAPTOP],
  ['a phone', PHONE],
] as const) {
  test(`the chip's dot leads to the new models, marked New, each with Add and what it costs, on ${name}`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    const chip = await arrive(page);
    await chip.click();

    const panel = await expectInView(page, viewport);
    await expect(chip).toHaveAttribute('aria-expanded', 'true');
    const section = panel.getByRole('region', { name: 'New models' });
    for (const model of KEPT) {
      await expect(
        section.getByRole('button', { name: `Add ${model}`, exact: true }),
      ).toBeVisible();
    }
    await expect(section.getByText('New', { exact: true })).toHaveCount(3);
    // The heading, the link and the models: no note on how they are added.
    await expect(section.getByRole('paragraph')).toHaveCount(0);
    const models = panel.getByRole('listbox', { name: 'Model', exact: true });
    await expect(models).toBeFocused();
    await expect(models.getByRole('option', { name: 'fixture-model' })).toBeInViewport({
      ratio: 1,
    });
    const [sectionBox, modelsBox] = [(await section.boundingBox())!, (await models.boundingBox())!];
    expect(sectionBox.y).toBeGreaterThanOrEqual(modelsBox.y + modelsBox.height);
    expect(await section.evaluate((element) => element.scrollHeight - element.clientHeight)).toBe(
      0,
    );
    expect(await section.evaluate((element) => getComputedStyle(element).overflowY)).toBe(
      'visible',
    );
    const jump = panel.getByRole('button', { name: /^\d new models? available$/ });
    if (viewport === LAPTOP) {
      const column = (await panel.locator('[data-run-setting="model"]').boundingBox())!;
      expect((await jump.boundingBox())!.y - column.y).toBeLessThan(20);
      await expect(chip.locator('[data-new-models]')).toHaveCount(1);
      await jump.click();
      const first = section.getByRole('button', { name: 'Add kept-a', exact: true });
      await expect(first).toBeFocused();
      await expect(first).toBeInViewport({ ratio: 1 });
      await seeEach(page, KEPT);
    } else {
      for (const model of KEPT) {
        await expect(
          section.getByRole('button', { name: `Add ${model}`, exact: true }),
        ).toBeInViewport({ ratio: 1 });
      }
    }
    await expect(chip.locator('[data-new-models]')).toHaveCount(0);
    await expect(jump).toHaveCount(0);
    await page.screenshot({ path: info.outputPath(`new-models-list-${viewport.width}.png`) });

    await page.keyboard.press('Escape');
    await expect(panel).toBeHidden();
    await expect(chip).toBeFocused();
    await chip.click();
    await expect(section.getByRole('button', { name: 'Add kept-a', exact: true })).toBeVisible();
  });
}

test('a keyboard opens the panel, adds a model, and goes on to the next', async ({ page }) => {
  await page.setViewportSize(LAPTOP);
  const chip = await arrive(page);
  await chip.focus();
  await page.keyboard.press('Enter');
  const panel = page.getByRole('dialog', { name: CHIP });
  await expect(panel.getByRole('listbox', { name: 'Model', exact: true })).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(panel.getByRole('link', { name: 'Open Settings → Models' })).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(panel.getByRole('button', { name: 'Add kept-a', exact: true })).toBeFocused();
  await page.keyboard.press('Tab');
  const second = panel.getByRole('button', { name: 'Add kept-b', exact: true });
  await expect(second).toBeFocused();
  await expect(second).toBeInViewport({ ratio: 1 });

  const added = page.waitForRequest(`**/model-connections/${CONNECTION_ID}/models`);
  await page.keyboard.press('Enter');
  expect((await added).postDataJSON()).toEqual({ model: 'kept-b' });
  await expect(panel.getByRole('button', { name: /kept-b/ })).toHaveCount(0);
  await expect(panel.getByRole('button', { name: 'Add kept-c', exact: true })).toBeFocused();

  await page.keyboard.press('Shift+Tab');
  await expect(panel.getByRole('button', { name: 'Add kept-a', exact: true })).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(panel.getByRole('link', { name: 'Open Settings → Models' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(panel).toBeHidden();
  await expect(chip).toBeFocused();
});

test('the way to the new models is offered once they are downloaded', async ({ page }) => {
  await page.setViewportSize(LAPTOP);
  const parts = await holdParts(page, ['RunSettingsChoices']);
  await (await arrive(page)).click();
  const panel = page.getByRole('dialog', { name: CHIP });
  const jump = panel.getByRole('button', { name: /new models? available$/ });
  await expect(panel.getByText('Loading')).toBeVisible();
  await expect(jump).toHaveCount(0);
  parts.release();
  await jump.click();
  await expect(
    panel
      .getByRole('region', { name: 'New models' })
      .getByRole('button', { name: /^Add / })
      .first(),
  ).toBeFocused();
});

test('rows out of view stay new until they are scrolled into view', async ({ page }) => {
  await page.setViewportSize(LAPTOP);
  // Enough that the list never shows the middle one from either end, however tall it is.
  const many = [...'abcdefghijklm'].map((letter) => `kept-${letter}`);
  // Registered last, so it answers before the one every test shares.
  await page.route('**/api/v1/agent/model-connections/kept-models', (route) =>
    route.fulfill({
      json: {
        offers: [
          {
            connection_id: CONNECTION_ID,
            connection_name: 'Fixture provider',
            models: many,
            room: 13,
          },
        ],
      },
    }),
  );
  const remembered = () =>
    page.evaluate(
      (key) => JSON.parse(localStorage.getItem(key) ?? '[]') as string[],
      'agents.kept-models.dismissed',
    );
  const chip = await arrive(page);
  await chip.click();
  const panel = page.getByRole('dialog', { name: CHIP });
  const section = panel.getByRole('region', { name: 'New models' });
  await expect(
    section.getByRole('button', { name: 'Add kept-m', exact: true }),
  ).not.toBeInViewport();
  await panel.getByRole('button', { name: /^\d+ new models available$/ }).click();
  await expect(section.getByRole('button', { name: 'Add kept-a', exact: true })).toBeInViewport();
  await expect.poll(remembered).toContain('kept-a');
  expect(await remembered()).not.toContain('kept-m');
  await expect(chip.locator('[data-new-models]')).toHaveCount(1);

  // A jump to the end passes rows it never shows: those stay new.
  await section.evaluate((element) => {
    const list = element.parentElement!;
    list.scrollTop = list.scrollHeight;
  });
  await page.waitForTimeout(200);
  expect(await remembered()).toContain('kept-m');
  expect(await remembered()).not.toContain('kept-f');
  await expect(chip.locator('[data-new-models]')).toHaveCount(1);
  await seeEach(page, many);
  await expect(chip.locator('[data-new-models]')).toHaveCount(0);
  expect([...(await remembered())].sort()).toEqual(many);
});

for (const [name, viewport] of [
  ['a laptop', LAPTOP],
  ['a phone', PHONE],
] as const) {
  test(`its link lands on the same models in Settings, seen and so no longer New, on ${name}`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    const chip = await arrive(page);
    await chip.click();
    await seeEach(page, KEPT);
    await expect(chip.locator('[data-new-models]')).toHaveCount(0);
    await page.getByRole('link', { name: 'Open Settings → Models' }).click();

    await expect(page).toHaveURL(/\/settings\/models#settings-new-models$/);
    const section = page.getByRole('region', { name: 'Personal model connections', exact: true });
    await expect(
      section.getByRole('button', { name: 'Personal model connections', exact: true }),
    ).toHaveAttribute('aria-expanded', 'true');
    const offered = section.getByRole('group', { name: 'Also available on Fixture provider' });
    await expect(offered).toBeInViewport();
    await expect(offered.getByRole('button', { name: 'Add kept-a', exact: true })).toBeInViewport();
    await expect(offered.getByText('New', { exact: true })).toHaveCount(0);
    await page.screenshot({ path: info.outputPath(`new-models-settings-${viewport.width}.png`) });
  });
}

test('a connection keeps Delete in its More menu and the reasoning levels in each model’s row', async ({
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
  await expect(card.getByRole('menuitem')).toHaveText([
    'Refresh reasoning levels',
    'Disable',
    'Delete',
  ]);
  await expect(card.getByRole('menuitem', { name: 'Refresh reasoning levels' })).toBeFocused();
  const remove = card.getByRole('menuitem', { name: 'Delete', exact: true });
  await expect(remove).toBeInViewport({ ratio: 1 });
  await page.keyboard.press('Escape');
  await expect(remove).toBeHidden();
  await expect(more).toBeFocused();

  const rows = card.getByRole('button', { name: /^Details for / });
  await expect(rows).toHaveCount(5);
  for (const row of await rows.all()) {
    await row.click();
    await expect(row).toHaveAttribute('aria-expanded', 'true');
  }
  await expect(card.getByText('Works', { exact: true }).first()).toBeVisible();
  await expect(card.getByText(/^The provider does not say which reasoning levels/)).toHaveCount(5);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
    LAPTOP.width,
  );
  await page.screenshot({ path: info.outputPath('connection-card-details.png'), fullPage: true });
});
