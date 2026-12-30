import { listButton, state, taskHeader } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';
import { agentConfig, offers } from './modelConnectionFixtures';

async function openRunSettings(page: import('@playwright/test').Page) {
  const chip = page.getByRole('button', { name: 'Agent, model and reasoning' });
  if ((await chip.getAttribute('aria-expanded')) !== 'true') await chip.click();
  await expect(page.getByRole('dialog', { name: 'Agent, model and reasoning' })).toBeVisible();
}

const variants = [
  { name: 'desktop light', width: 1440, height: 900, theme: 'light' },
  { name: 'mobile dark', width: 390, height: 844, theme: 'dark' },
] as const;

test.beforeEach(async ({ page }) => {
  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({
      json: {
        id: 'browser-owner',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    }),
  );
});

test.afterEach(async ({ request }) => {
  const seen = await state(request);
  expect(seen.unknown).toEqual([]);
  expect(seen.creates).toEqual([]);
});

for (const variant of variants) {
  test(`composer run settings and repository menu share one surface (${variant.name})`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width: variant.width, height: variant.height });
    await page.addInitScript((theme) => localStorage.setItem('agents.theme', theme), variant.theme);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto('/');
    await settled(page.locator('main'));
    const repository = page.getByRole('button', { name: /^Project:/ });
    await expect(repository).toBeVisible();

    await openRunSettings(page);
    const panel = page.getByRole('dialog', { name: 'Agent, model and reasoning' });
    const models = panel.getByRole('listbox', { name: 'Model', exact: true });
    await expect(models).toBeFocused();
    await expect(models.getByRole('option', { name: 'fixture-model' })).toBeVisible();
    await expect(panel.getByRole('radio', { name: 'Codex', exact: true })).toBeChecked();
    await expect(panel.locator('[aria-haspopup]')).toHaveCount(0);
    const panelBox = await panel.boundingBox();
    expect(panelBox).not.toBeNull();
    expect(panelBox!.x).toBeGreaterThanOrEqual(0);
    expect(panelBox!.x + panelBox!.width).toBeLessThanOrEqual(variant.width);
    await page.screenshot({
      path: testInfo.outputPath(`composer-run-settings-${variant.name.replace(' ', '-')}.png`),
      animations: 'disabled',
    });
    await page.keyboard.press('Escape');
    await expect(panel).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Agent, model and reasoning' })).toBeFocused();

    await repository.click();
    const repositoryPanel = page.getByRole('dialog', { name: 'Project', exact: true });
    await expect(repositoryPanel).toBeVisible();
    const search = repositoryPanel.getByRole('searchbox', { name: 'Search repositories…' });
    await expect(search).toBeFocused();
    await page.screenshot({
      path: testInfo.outputPath(`repository-menu-${variant.name.replace(' ', '-')}.png`),
    });
    await search.fill('fixture');
    await expect(
      repositoryPanel.getByRole('button', { name: 'fixture/repository', exact: true }),
    ).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(repositoryPanel).toHaveCount(0);
    await expect(repository).toBeFocused();
    await expect(page.locator('select, datalist')).toHaveCount(0);
  });

  test(`shell and task action menus share one surface (${variant.name})`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width: variant.width, height: variant.height });
    await page.addInitScript((theme) => localStorage.setItem('agents.theme', theme), variant.theme);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto('/source');
    await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
    await settled(page.locator('main'));

    if (variant.name === 'mobile dark') {
      await listButton(page).click();
    }
    const account = page.getByRole('button', { name: /^Account menu/ }).first();
    await account.click();
    const accountMenu = page.getByRole('menu', { name: 'Account menu' });
    await expect(accountMenu).toBeVisible();
    const accountBox = await accountMenu.boundingBox();
    expect(accountBox).not.toBeNull();
    expect(accountBox!.x).toBeGreaterThanOrEqual(0);
    expect(accountBox!.y).toBeGreaterThanOrEqual(0);
    expect(accountBox!.x + accountBox!.width).toBeLessThanOrEqual(variant.width);
    expect(accountBox!.y + accountBox!.height).toBeLessThanOrEqual(variant.height);
    await page.screenshot({
      path: testInfo.outputPath(`account-menu-${variant.name.replace(' ', '-')}.png`),
      animations: 'disabled',
    });
    await page.keyboard.press('Escape');
    await expect(accountMenu).toHaveCount(0);
    await expect(account).toBeFocused();

    // On a phone it is in the list's head.
    if (variant.name !== 'mobile dark') {
      await page.getByRole('button', { name: 'Search and filter tasks', exact: true }).click();
    }
    await page.getByRole('button', { name: 'View options', exact: true }).click();
    const viewMenu = page.getByRole('menu', { name: 'View options' });
    await expect(viewMenu).toBeVisible();
    await expect(viewMenu.getByRole('menuitemradio')).toHaveCount(4);
    await page.screenshot({
      path: testInfo.outputPath(`sidebar-view-menu-${variant.name.replace(' ', '-')}.png`),
      animations: 'disabled',
    });
    await page.keyboard.press('Escape');
    await expect(viewMenu).toHaveCount(0);

    // On a phone a sheet holds them (`phone-bar.spec.ts`).
    if (variant.name === 'mobile dark') return;
    const actions = page.getByRole('button', { name: 'Task actions', exact: true });
    await actions.click();
    const actionsMenu = page.getByRole('menu', { name: 'Task actions' });
    await expect(actionsMenu).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`task-actions-menu-${variant.name.replace(' ', '-')}.png`),
      animations: 'disabled',
    });
    await page.keyboard.press('Escape');
    await expect(actionsMenu).toHaveCount(0);
    await expect(actions).toBeFocused();
  });
}

for (const variant of variants) {
  test(`admin form Select matches the same surface (${variant.name})`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width: variant.width, height: variant.height });
    await page.addInitScript((theme) => localStorage.setItem('agents.theme', theme), variant.theme);
    await page.route('**/api/admin/agent/settings', (route) =>
      route.fulfill({
        json: {
          revision: 1,
          definitions: [],
          values: {},
          secret_configured: {},
          setup: { required: false, groups: [], bootstrap_missing: [] },
        },
      }),
    );
    await new SettingsServer().route(page);
    await page.route('**/api/admin/agent/database-tools', (route) =>
      route.fulfill({ json: { enabled: false, available: false, url: null } }),
    );
    await page.route('**/api/admin/agent/database-backup', (route) =>
      route.fulfill({ json: { enabled: false, available: true } }),
    );
    await page.route('**/api/admin/agent/database/tables', (route) =>
      route.fulfill({
        json: {
          tables: ['agent_jobs', 'agent_threads', 'agent_attempts'].map((name) => ({
            name,
            columns: [{ name: 'id', data_type: 'uuid', nullable: false }],
            primary_key: ['id'],
          })),
        },
      }),
    );
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto('/admin/database');
    await settled(page.locator('main'));
    const table = page.getByRole('combobox', { name: 'Table', exact: true });
    await table.click();
    const listbox = page.getByRole('listbox').first();
    await expect(listbox).toBeVisible();
    const bounds = await listbox.boundingBox();
    expect(bounds).not.toBeNull();
    expect(bounds!.x).toBeGreaterThanOrEqual(0);
    expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(variant.width);
    await page.screenshot({
      path: testInfo.outputPath(`admin-select-${variant.name.replace(' ', '-')}.png`),
      animations: 'disabled',
    });
    await page.keyboard.press('Escape');
    await expect(page.getByRole('listbox')).toHaveCount(0);
    await expect(table).toBeFocused();
  });
}

for (const theme of ['light', 'dark'] as const) {
  test(`action menus focus their first and last row (${theme})`, async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.addInitScript((value) => localStorage.setItem('agents.theme', value), theme);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto('/source');
    await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
    await settled(page.locator('main'));

    const actions = page.getByRole('button', { name: 'Task actions', exact: true });
    await actions.click();
    const menu = page.getByRole('menu', { name: 'Task actions' });
    await expect(menu).toBeVisible();
    // A browser cannot focus a row while the panel is still visibility:hidden.
    await expect(menu.getByRole('menuitem').first()).toBeFocused();

    await page.keyboard.press('End');
    await expect(menu.getByRole('menuitem').last()).toBeFocused();
    await page.keyboard.press('Home');
    await expect(menu.getByRole('menuitem').first()).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(menu).toHaveCount(0);
    await expect(actions).toBeFocused();
  });
}

test('a menu’s text leaves no word alone on its last line', async ({ page }) => {
  await page.goto('/source');
  await page.getByRole('button', { name: /^Task actions$/ }).click();
  // The rows are short, so the test adds a line that wraps.
  const text = 'Only changes the display, not how the agent runs.';
  await page.getByRole('menu').evaluate((menu, line) => {
    const element = document.createElement('div');
    element.style.width = '254px';
    element.style.fontSize = '12px';
    element.textContent = line;
    menu.append(element);
  }, text);
  const description = page.getByRole('menu').getByText(text);
  await expect(description).toBeVisible();
  const wordsOnLastLine = () =>
    description.evaluate((element) => {
      const text = element.firstChild as Text;
      const tops = [...text.data.matchAll(/\S+/g)].map((word) => {
        const range = document.createRange();
        range.setStart(text, word.index);
        range.setEnd(text, word.index + word[0].length);
        return range.getBoundingClientRect().top;
      });
      return tops.filter((top) => top === tops.at(-1)).length;
    });
  expect(await wordsOnLastLine()).toBeGreaterThan(1);
  // Without the shared rule the last word does stand alone, so this measures it.
  await description.evaluate((element) => element.style.setProperty('text-wrap-style', 'auto'));
  expect(await wordsOnLastLine()).toBe(1);
});

test('a long repository list scrolls inside its bounded panel above the footer', async ({
  page,
}) => {
  const repos = Array.from({ length: 50 }, (_, index) => `owner/repository-${index}`);
  await page.route('**/api/v1/agent/config', (route) =>
    route.fulfill({
      json: agentConfig({
        repos,
        runtimes: ['codex'],
        default_model: 'fixture-model',
        github_connected: true,
        github_install_url: null,
      }),
    }),
  );
  await page.setViewportSize({ width: 390, height: 480 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/');
  await settled(page.locator('main'));
  const repository = page.getByRole('button', { name: /^Project:/ });
  await repository.click();
  const panel = page.getByRole('dialog', { name: 'Project', exact: true });
  const search = panel.getByRole('searchbox', { name: 'Search repositories…' });
  await expect(search).toBeFocused();

  const panelBox = await panel.boundingBox();
  expect(panelBox).not.toBeNull();
  expect(panelBox!.y).toBeGreaterThanOrEqual(0);
  expect(panelBox!.y + panelBox!.height).toBeLessThanOrEqual(480);
  const footer = panel.getByRole('button', { name: 'Refresh', exact: true });
  await expect(footer).toBeVisible();
  const footerBox = await footer.boundingBox();
  expect(footerBox!.y + footerBox!.height).toBeLessThanOrEqual(panelBox!.y + panelBox!.height);

  const list = panel.locator('div[class*="overflow-y-auto"]').first();
  const scroll = await list.evaluate((element) => ({
    client: element.clientHeight,
    total: element.scrollHeight,
    overflow: getComputedStyle(element).overflowY,
  }));
  expect(scroll.overflow).toBe('auto');
  expect(scroll.total).toBeGreaterThan(scroll.client);

  const last = panel.getByRole('button', { name: 'owner/repository-49', exact: true });
  await last.scrollIntoViewIfNeeded();
  await expect(last).toBeVisible();
  await expect(footer).toBeVisible();
});

// The command list leaves the caret in the box, so where neither side of the box has room for all
// of it, it stays beside the box and scrolls.
test.describe('on a short touch screen', () => {
  test.use({ viewport: { width: 414, height: 600 }, isMobile: true, hasTouch: true });

  test('the command list leaves the line with the caret uncovered', async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto('/');
    await settled(page.locator('main'));
    const box = page.getByRole('textbox', { name: 'What shall we build?' });
    await expect(page.getByRole('button', { name: /^Project:/ })).toBeVisible();
    await box.tap();
    await page.keyboard.type('/');
    const list = page.getByRole('listbox', { name: 'Commands' });
    await expect(list).toBeVisible();
    await expect(box).toBeFocused();

    const field = (await box.boundingBox())!;
    const panel = (await list.locator('..').boundingBox())!;
    expect(
      panel.y + panel.height <= field.y || panel.y >= field.y + field.height,
      `the list (${panel.y}–${panel.y + panel.height}) overlaps the box (${field.y}–${field.y + field.height})`,
    ).toBe(true);
    expect(
      await box.evaluate((element) => {
        const bounds = element.getBoundingClientRect();
        return document.elementFromPoint(bounds.left + 20, bounds.top + 20) === element;
      }),
    ).toBe(true);
    const last = list.getByRole('option').last();
    await last.scrollIntoViewIfNeeded();
    await expect(last).toBeInViewport();
  });
});

test('a real containing block does not displace the task actions menu', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  await settled(page.locator('main'));
  // `will-change: transform` makes the header the containing block of its inline fixed-position
  // menu without moving anything.
  await taskHeader(page).evaluate((element) => {
    (element as HTMLElement).style.willChange = 'transform';
  });
  const actions = page.getByRole('button', { name: 'Task actions', exact: true });
  const trigger = await actions.boundingBox();
  await actions.click();
  const menu = page.getByRole('menu', { name: 'Task actions' });
  await expect(menu).toBeVisible();
  await expect(menu.getByRole('menuitem').first()).toBeFocused();
  const firstFrameGap = await menu.evaluate((element, box) => {
    const rect = element.getBoundingClientRect();
    return box ? Math.round(rect.top - (box.y + box.height)) : null;
  }, trigger);
  expect(firstFrameGap).toBe(4);
  const box = await menu.boundingBox();
  expect(box!.x).toBeGreaterThanOrEqual(0);
  expect(box!.y).toBeGreaterThanOrEqual(0);
  expect(box!.y + box!.height).toBeLessThanOrEqual(900);
});

test('scrolling keeps a fixed picker beside its trigger without overshoot', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 560 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.route('**/api/v1/agent/config', (route) =>
    route.fulfill({
      json: agentConfig({
        repos: ['fixture/repository'],
        runtimes: ['codex'],
        default_model: 'model-a',
        default_model_connection_id: `mconn_${'c'.repeat(32)}`,
        model_connections_enabled: true,
        model_connections: [
          {
            id: `mconn_${'c'.repeat(32)}`,
            name: 'Fixture provider',
            models: ['model-a', 'model-b', 'model-c', 'model-d', 'model-e'],
            ...offers(
              Object.fromEntries(
                ['model-a', 'model-b', 'model-c', 'model-d', 'model-e'].map((model) => [
                  model,
                  ['codex'],
                ]),
              ),
            ),
          },
        ],
        github_connected: true,
        github_install_url: null,
      }),
    }),
  );
  await page.goto('/');
  await settled(page.locator('main'));
  await openRunSettings(page);

  const samples = await page.evaluate(async () => {
    const name = 'Agent, model and reasoning';
    const model = [...document.querySelectorAll<HTMLButtonElement>('button')].find(
      (button) => button.getAttribute('aria-label') === name,
    );
    const dialog = document.querySelector<HTMLElement>(`[role="dialog"][aria-label="${name}"]`);
    const main = document.querySelector('main');
    const composer = model?.closest('.ui-composer');
    if (!model || !dialog || !main || !composer) throw new Error('Menu or trigger missing');
    const gaps: number[] = [];
    let stop = false;
    // The panel is under the composer and stays there as the page scrolls. A positive gap is how
    // far outside the composer's nearest edge the panel sits; above 8px is an overshoot.
    const sample = () => {
      const trigger = composer.getBoundingClientRect();
      const box = dialog.getBoundingClientRect();
      gaps.push(
        Math.round(box.top >= trigger.bottom ? box.top - trigger.bottom : trigger.top - box.bottom),
      );
      if (!stop) requestAnimationFrame(sample);
    };
    requestAnimationFrame(sample);
    for (let step = 0; step < 6; step += 1) {
      main.scrollBy(0, 40);
      await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    }
    await new Promise((resolve) => setTimeout(resolve, 120));
    stop = true;
    return gaps;
  });
  expect(samples.at(-1)).toBe(8);
  expect(Math.min(...samples)).toBeGreaterThanOrEqual(7);
  expect(Math.max(...samples)).toBeLessThanOrEqual(9);
});

test('hovering one model and arrowing to another highlights only the active row', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.route('**/api/v1/agent/config', (route) =>
    route.fulfill({
      json: agentConfig({
        repos: ['fixture/repository'],
        runtimes: ['codex'],
        default_model: 'model-a',
        default_model_connection_id: `mconn_${'c'.repeat(32)}`,
        model_connections_enabled: true,
        model_connections: [
          {
            id: `mconn_${'c'.repeat(32)}`,
            name: 'Fixture provider',
            models: ['model-a', 'model-b', 'model-c', 'model-d'],
            ...offers(
              Object.fromEntries(
                ['model-a', 'model-b', 'model-c', 'model-d'].map((model) => [model, ['codex']]),
              ),
            ),
          },
        ],
        github_connected: true,
        github_install_url: null,
      }),
    }),
  );
  await page.goto('/');
  await settled(page.locator('main'));
  await openRunSettings(page);
  const panel = page.getByRole('listbox', { name: 'Model', exact: true });
  const option = (name: string) => panel.getByRole('option', { name, exact: true });
  await option('model-b').hover();
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('ArrowDown');
  const backgrounds = await panel.locator('[role="option"]').evaluateAll((rows) =>
    rows.map((row) => ({
      name: row.getAttribute('aria-label') ?? row.textContent,
      background: getComputedStyle(row).backgroundColor,
      hover: row.matches(':hover'),
    })),
  );
  const byName = Object.fromEntries(backgrounds.map((row) => [row.name, row]));
  expect(byName['model-a'].background).not.toBe('rgba(0, 0, 0, 0)');
  expect(byName['model-d'].background).toBe('rgb(240, 240, 243)');
  expect(byName['model-b'].background).toBe('rgba(0, 0, 0, 0)');
  expect(byName['model-c'].background).toBe('rgba(0, 0, 0, 0)');
  expect(backgrounds.filter((row) => row.hover).map((row) => row.name)).toEqual(['model-b']);
});
for (const theme of ['light', 'dark']) {
  test(`account menu highlights rows only on hover or keyboard navigation (${theme})`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.addInitScript((value) => localStorage.setItem('agents.theme', value), theme);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto('/source');
    await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
    await settled(page.locator('main'));

    const account = page.getByRole('button', { name: /^Account menu/ }).first();
    const menu = page.getByRole('menu', { name: 'Account menu', exact: true });
    const settings = menu.getByRole('menuitem', { name: 'My settings', exact: true });
    const background = (row = settings) =>
      row.evaluate((element) => getComputedStyle(element).backgroundColor);

    await account.click();
    await page.mouse.move(0, 0);
    await expect(menu).toBeFocused();
    await expect.poll(background).toBe('rgba(0, 0, 0, 0)');
    await page.screenshot({ path: testInfo.outputPath(`account-pointer-open-${theme}.png`) });

    await settings.hover();
    await expect.poll(background).not.toBe('rgba(0, 0, 0, 0)');
    await menu.getByRole('menuitem', { name: 'Switch account', exact: true }).hover();
    await expect.poll(background).toBe('rgba(0, 0, 0, 0)');
    await page.keyboard.press('ArrowDown');
    await expect(settings).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(account).toBeFocused();

    // Up opens a menu on its last row, as on every menu button.
    const logOut = menu.getByRole('menuitem', { name: 'Log out', exact: true });
    for (const [key, row] of [
      ['Enter', settings],
      ['Space', settings],
      ['ArrowDown', settings],
      ['ArrowUp', logOut],
    ] as const) {
      await account.press(key);
      await expect(row).toBeFocused();
      await expect.poll(() => background(row)).not.toBe('rgba(0, 0, 0, 0)');
      await page.keyboard.press('Escape');
      await expect(menu).toHaveCount(0);
      await expect(account).toBeFocused();
    }

    await account.click();
    await page.mouse.move(0, 0);
    await expect(menu).toBeFocused();
    await expect.poll(background).toBe('rgba(0, 0, 0, 0)');
    await page.keyboard.press('ArrowUp');
    await expect(menu.getByRole('menuitem', { name: 'Log out', exact: true })).toBeFocused();
    await page.keyboard.press('Escape');
  });
}

test('account navigation links and repository footer anchors highlight on hover', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  await settled(page.locator('main'));

  const account = page.getByRole('button', { name: /^Account menu/ }).first();
  await account.click();
  const menu = page.getByRole('menu', { name: 'Account menu' });
  await expect(menu).toBeVisible();
  const settings = menu.getByRole('menuitem', { name: 'Switch account', exact: true });
  await page.mouse.move(0, 0);
  expect(await settings.evaluate((element) => getComputedStyle(element).backgroundColor)).toBe(
    'rgba(0, 0, 0, 0)',
  );
  await settings.hover();
  await expect
    .poll(() => settings.evaluate((element) => getComputedStyle(element).backgroundColor))
    .toBe('rgb(240, 240, 243)');
  await page.keyboard.press('Escape');

  await page.goto('/');
  await expect(page.getByRole('button', { name: /^Project:/ })).toBeVisible();
  await settled(page.locator('main'));
  await page.getByRole('button', { name: /^Project:/ }).click();
  const repository = page.getByRole('dialog', { name: 'Project', exact: true });
  const footer = repository.getByRole('link', {
    name: 'Create on GitHub (opens in a new tab)',
    exact: true,
  });
  await page.mouse.move(0, 0);
  expect(await footer.evaluate((element) => getComputedStyle(element).backgroundColor)).toBe(
    'rgba(0, 0, 0, 0)',
  );
  await footer.hover();
  await expect
    .poll(() => footer.evaluate((element) => getComputedStyle(element).backgroundColor))
    .toBe('rgb(240, 240, 243)');
});

test('action rows keep a common inset and open from trigger arrows', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  await settled(page.locator('main'));

  const actions = page.getByRole('button', { name: 'Task actions', exact: true });
  await actions.focus();
  await page.keyboard.press('ArrowDown');
  const menu = page.getByRole('menu', { name: 'Task actions' });
  await expect(menu).toBeVisible();
  await expect(menu.getByRole('menuitem').first()).toBeFocused();

  const panelBox = await menu.boundingBox();
  const firstRow = await menu.getByRole('menuitem').first().boundingBox();
  expect(panelBox).not.toBeNull();
  expect(firstRow).not.toBeNull();
  expect(Math.round(firstRow!.x - panelBox!.x)).toBeGreaterThanOrEqual(6);
  expect(Math.round(firstRow!.y - panelBox!.y)).toBeGreaterThanOrEqual(6);

  await page.keyboard.press('ArrowUp');
  await expect(menu.getByRole('menuitem').last()).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(actions).toBeFocused();
});

/** Where each row's words start: the end of its 16px icon slot and the gap. */
async function labelEdges(rows: import('@playwright/test').Locator) {
  // `evaluateAll` waits for nothing, and a panel opens a moment after the click.
  await expect(rows.first()).toBeVisible();
  return rows.evaluateAll((elements) =>
    elements.map((element) => {
      const words = document.createTreeWalker(element, NodeFilter.SHOW_TEXT, (node) =>
        /\w/.test(node.textContent ?? '') ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP,
      );
      const range = document.createRange();
      range.selectNodeContents(words.nextNode()!);
      return Math.round(range.getBoundingClientRect().left);
    }),
  );
}

test('the rows of one menu start their words at one edge', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/');
  await settled(page.locator('main'));

  await page.getByRole('button', { name: /^Project:/ }).click();
  const project = page.getByRole('dialog', { name: 'Project', exact: true });
  await expect(project).toBeVisible();
  const edges = [
    ...(await labelEdges(project.locator('[data-repository-option]'))),
    ...(await labelEdges(project.getByRole('button', { name: 'Create repository' }))),
    ...(await labelEdges(project.getByRole('link', { name: /^Create on GitHub/ }))),
  ];
  expect(edges.length).toBeGreaterThan(3);
  expect(new Set(edges).size).toBe(1);
  await page.keyboard.press('Escape');

  await page.getByRole('button', { name: 'Prompt options' }).click();
  const options = page.getByRole('dialog', { name: 'Prompt options' });
  const controls = [
    ...(await labelEdges(options.getByRole('button', { name: 'Improve prompt' }))),
    ...(await labelEdges(options.locator('label'))),
  ];
  expect(new Set(controls).size).toBe(1);
  await page.keyboard.press('Escape');

  await page
    .getByRole('button', { name: /^More actions/ })
    .first()
    .click();
  const actions = page.getByRole('menu', { name: /^More actions/ }).getByRole('menuitem');
  await expect(actions).toHaveCount(3);
  expect(new Set(await labelEdges(actions)).size).toBe(1);
});

test('the embedded SSH list draws one card, unlike the outer add menu', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/');
  await settled(page.locator('main'));
  await page.getByRole('button', { name: 'Add to message' }).click();
  await page.getByRole('menuitem', { name: /SSH servers/ }).click();
  const panel = page.getByRole('dialog', { name: 'SSH servers' });
  await expect(panel).toBeVisible();
  const cards = await panel.locator('.shadow-card').count();
  expect(cards).toBe(0);
});
