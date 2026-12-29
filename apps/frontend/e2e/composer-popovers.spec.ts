import { type Locator, type Page } from '@playwright/test';
import { holdParts, part } from './buildParts';
import { messageBox, overlaps, state, taskRow } from './fixture';
import { expect, test } from './network-change';

// Every popover opens beside the box, on its control's side. On New task that is always under it,
// and for the Project picker under the row that holds it, below the box: where the room is short,
// the box rises with the popover and goes back afterwards. On a task page the box is at the bottom
// of the window and they open above it. A popover asks for 160px, or its own height; the run
// settings panel on a phone, for 180px of models.

const DESKTOP = { width: 1440, height: 900 };
const LAPTOP = { width: 1084, height: 685 };
const PHONE = { width: 404, height: 685 };
const TALL_PHONE = { width: 390, height: 844 };
const GAP = 8;
const LINE = 24;

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.route('**/api/v1/agent/config', async (route) => {
    const config = await (await route.fetch()).json();
    await route.fulfill({ json: { ...config, plugin_runtimes: ['codex'] } });
  });
});

test.afterEach(async ({ request }) => {
  const seen = await state(request);
  expect(seen.unknown).toEqual([]);
  expect(seen.creates).toEqual([]);
});

async function box(locator: Locator) {
  const found = await locator.boundingBox();
  expect(found).not.toBeNull();
  return found!;
}

async function expectInWindow(page: Page, locator: Locator) {
  const { width, height } = page.viewportSize()!;
  const found = await box(locator);
  expect(found.x).toBeGreaterThanOrEqual(0);
  expect(found.y).toBeGreaterThanOrEqual(0);
  expect(found.x + found.width).toBeLessThanOrEqual(width);
  expect(found.y + found.height).toBeLessThanOrEqual(height);
}

async function newTask(page: Page) {
  await page.goto('/?repo=fixture%2Frepository');
  const field = page.getByRole('textbox', { name: 'What shall we build?' });
  await expect(field).toBeVisible();
  await expect(page.getByRole('button', { name: 'Project: fixture/repository' })).toBeVisible();
  return field;
}

async function taskPage(page: Page) {
  await page.goto('/source');
  const field = page.getByLabel('Add a follow-up', { exact: true });
  await expect(field).toBeVisible();
  return field;
}

/** Both in one look: the box may be rising, and the popover with it. */
async function boxAndPanel(page: Page, panel: Locator, around = messageBox(page)) {
  await expect(panel).toBeVisible();
  const composer = await around.elementHandle();
  return panel.evaluate((element, around) => {
    const rect = (of: Element) => {
      const { x, y, width, height } = of.getBoundingClientRect();
      return { x, y, width, height };
    };
    return { composer: rect(around!), placed: rect(element) };
  }, composer);
}

/** Once the box has been still for longer than any frame a busy machine drops. */
async function still(locator: Locator) {
  await locator.evaluate(async (element) => {
    let top = element.getBoundingClientRect().top;
    let since = performance.now();
    while (performance.now() - since < 250) {
      await new Promise(requestAnimationFrame);
      const now = element.getBoundingClientRect().top;
      if (now !== top) since = performance.now();
      top = now;
    }
  });
}

async function expectUnderComposer(page: Page, panel: Locator, around = messageBox(page)) {
  const { composer, placed } = await boxAndPanel(page, panel, around);
  expect(Math.abs(placed.y - (composer.y + composer.height) - GAP)).toBeLessThan(1);
  await expectInWindow(page, panel);
  return { composer, placed };
}

async function expectAboveComposer(page: Page, panel: Locator) {
  const { composer, placed } = await boxAndPanel(page, panel);
  expect(Math.abs(composer.y - (placed.y + placed.height) - GAP)).toBeLessThan(1);
  await expectInWindow(page, panel);
  return { composer, placed };
}

function expectOnItsControl(
  page: Page,
  placed: { x: number; width: number },
  control: { x: number },
  composer: { x: number; width: number },
) {
  const right = Math.min(
    page.viewportSize()!.width - 8,
    composer.width >= placed.width ? composer.x + composer.width : Infinity,
  );
  expect(Math.abs(placed.x - Math.max(8, Math.min(control.x, right - placed.width)))).toBeLessThan(
    1,
  );
}

for (const size of [DESKTOP, LAPTOP, TALL_PHONE]) {
  test(`on New task the Project picker and the run settings open under the box, on their controls (${size.width}x${size.height})`, async ({
    page,
  }) => {
    await page.setViewportSize(size);
    await newTask(page);
    const composerBefore = await box(messageBox(page));

    const project = page.getByRole('button', { name: 'Project: fixture/repository' });
    await project.click();
    const projects = page.getByRole('dialog', { name: 'Project', exact: true });
    await expect(projects.getByRole('searchbox')).toBeFocused();
    let { composer, placed } = await expectUnderComposer(page, projects, taskRow(page));
    expectOnItsControl(page, placed, await box(project), composer);
    if (size !== TALL_PHONE) {
      expect(Math.abs(placed.width - 560)).toBeLessThan(1);
      const cut = await projects.evaluate((panel) =>
        [...panel.querySelectorAll<HTMLElement>('.truncate')]
          .filter((label) => label.scrollWidth > label.clientWidth)
          .map((label) => label.textContent),
      );
      expect(cut).toEqual([]);
    }
    await page.keyboard.press('Escape');
    await expect(projects).toBeHidden();

    const chip = page.getByRole('button', { name: 'Agent, model and reasoning' });
    await chip.click();
    const settings = page.getByRole('dialog', { name: 'Agent, model and reasoning' });
    await expect(settings.getByRole('listbox', { name: 'Model', exact: true })).toBeFocused();
    ({ composer, placed } = await expectUnderComposer(page, settings));
    expectOnItsControl(page, placed, await box(chip), composer);
    const [agents, models, reasoning] = await Promise.all(
      ['agent', 'model', 'reasoning'].map((name) =>
        box(settings.locator(`[data-run-setting="${name}"]`)),
      ),
    );
    if (size === TALL_PHONE) {
      expect(agents.y + agents.height).toBeLessThanOrEqual(models.y + 0.5);
      expect(Math.abs(models.width - placed.width)).toBeLessThan(3);
    } else {
      expect(agents.x + agents.width).toBeLessThanOrEqual(models.x + 0.5);
      expect(Math.abs(agents.y - models.y)).toBeLessThan(1);
    }
    expect(reasoning.y).toBeGreaterThanOrEqual(agents.y + agents.height - 0.5);
    expect(reasoning.y).toBeGreaterThanOrEqual(models.y + models.height - 0.5);
    expect(Math.abs(reasoning.width - placed.width)).toBeLessThan(3);
    await page.keyboard.press('Escape');
    await expect(settings).toBeHidden();
    await expect.poll(() => box(messageBox(page))).toEqual(composerBefore);
  });
}

test('the run settings list eight agents a row each, in view or scrolled to, beside the models', async ({
  page,
}) => {
  const agents = ['antigravity', 'claude-code', 'codex', 'grok', 'kilo', 'muse', 'opencode', 'pi'];
  // Registered last, so it answers before the one every test shares.
  await page.route('**/api/v1/agent/config', async (route) => {
    const config = await (await route.fetch()).json();
    const [connection] = config.model_connections;
    const [model] = connection.models;
    const levels = { status: 'supported', levels: ['low', 'medium', 'high', 'max'] };
    await route.fulfill({
      json: {
        ...config,
        runtimes: agents,
        model_connections: [
          {
            ...connection,
            model_runtimes: { [model]: agents },
            model_efforts: {
              [model]: Object.fromEntries(agents.map((agent) => [agent, levels])),
            },
          },
        ],
      },
    });
  });
  for (const size of [DESKTOP, LAPTOP, TALL_PHONE]) {
    await page.setViewportSize(size);
    await newTask(page);
    await page.getByRole('button', { name: 'Agent, model and reasoning' }).click();
    const settings = page.getByRole('dialog', { name: 'Agent, model and reasoning' });
    await expectUnderComposer(page, settings);
    const group = settings.getByRole('radiogroup', { name: 'Agent' });
    await expect(group.getByRole('radio')).toHaveCount(8);
    const rows = await group.locator('label').evaluateAll((labels) =>
      labels.map((label) => {
        const name = label.querySelector('span span')!;
        return {
          top: Math.round(label.getBoundingClientRect().top),
          left: Math.round(label.getBoundingClientRect().left),
          cut: name.scrollWidth - name.clientWidth,
        };
      }),
    );
    expect(new Set(rows.map((row) => row.top)).size).toBe(size === TALL_PHONE ? 1 : 8);
    expect(new Set(rows.map((row) => row.left)).size).toBe(size === TALL_PHONE ? 8 : 1);
    expect(rows.map((row) => row.cut)).toEqual(Array(8).fill(0));
    await expect(group.locator('label:has(input:checked)')).toBeInViewport({ ratio: 1 });
    await group.getByRole('radio', { checked: true }).focus();
    await page.keyboard.press('End');
    const last = group.getByRole('radio', { name: 'pi', exact: true });
    await expect(last).toBeFocused();
    await expect(group.locator('label').last()).toBeInViewport({ ratio: 1 });
    await expect(settings.getByRole('option', { name: 'fixture-model' })).toBeInViewport({
      ratio: 1,
    });
    const reasoning = settings.getByRole('radiogroup', { name: 'Reasoning' });
    await expect(reasoning).toBeInViewport({ ratio: 1 });
    await expect(reasoning.getByRole('radio')).toHaveCount(5);
    const tops = await reasoning
      .locator('label')
      .evaluateAll((labels) =>
        labels.map((label) => Math.round(label.getBoundingClientRect().top)),
      );
    expect(new Set(tops).size).toBe(1);
    await expectInWindow(page, settings);
    await last.focus();
    await page.keyboard.press('Space');
    await expect(last).toBeChecked();
    await page.keyboard.press('Escape');
    await expect(settings).toBeHidden();
    await page.getByRole('button', { name: 'Agent, model and reasoning' }).click();
    await expect(group.locator('label:has(input:checked)')).toBeInViewport({ ratio: 1 });
    await expect(group.getByRole('radio', { name: 'pi', exact: true })).toBeChecked();
    await page.keyboard.press('Escape');
    await expect(settings).toBeHidden();
  }
});

for (const size of [DESKTOP, LAPTOP, PHONE, { width: 1084, height: 440 }]) {
  test(`the + menu is 280px wide on its button and in the window, its last row in reach (${size.width}x${size.height})`, async ({
    page,
  }) => {
    await page.setViewportSize(size);
    await newTask(page);
    const composer = messageBox(page);
    const before = await box(composer);
    const plus = page.getByRole('button', { name: 'Add to message' });
    await plus.click();
    const menu = page.getByRole('menu', { name: 'Add to message' });
    await expect(menu).toBeVisible();
    const placed = await box(menu);
    expect(Math.abs(placed.width - 280)).toBeLessThan(1);
    expect(Math.abs(placed.x - (await box(plus)).x)).toBeLessThan(1);
    await expectInWindow(page, menu);
    await expectUnderComposer(page, menu);
    // Only the last window has less than the menu needs under the box, which rises for it.
    if (size.height > 440) {
      expect(await box(composer)).toEqual(before);
      expect(overlaps(placed, before)).toBe(false);
    } else {
      expect((await box(composer)).y).toBeLessThan(before.y);
    }
    if (size === DESKTOP) {
      expect(await menu.evaluate((el) => el.scrollHeight - el.clientHeight)).toBe(0);
    }

    await page.keyboard.press('End');
    const last = menu.getByRole('menuitem', { name: /Environment/ });
    await expect(last).toBeFocused();
    await expect(last).toBeInViewport({ ratio: 1 });
    const lastBox = await box(last);
    expect(lastBox.y + lastBox.height).toBeLessThanOrEqual(placed.y + placed.height);
  });
}

test('on a task page, where the box is at the bottom of the window, its popovers open above it', async ({
  page,
}) => {
  await page.setViewportSize(LAPTOP);
  await taskPage(page);
  const plus = page.getByRole('button', { name: 'Add to message' });
  await plus.click();
  const menu = page.getByRole('menu', { name: 'Add to message' });
  await expect(menu).toBeVisible();
  let { composer, placed } = await expectAboveComposer(page, menu);
  expect(Math.abs(placed.width - 280)).toBeLessThan(1);
  expectOnItsControl(page, placed, await box(plus), composer);
  expect(await menu.evaluate((el) => el.scrollHeight - el.clientHeight)).toBe(0);
  await page.keyboard.press('Escape');
  await expect(menu).toBeHidden();

  for (const name of ['Model for this run', 'Reasoning for this run']) {
    const control = page.getByRole('button', { name, exact: true });
    await control.click();
    const list = page.getByRole('dialog', { name, exact: true });
    await expect(list).toBeVisible();
    ({ composer, placed } = await expectAboveComposer(page, list));
    expectOnItsControl(page, placed, await box(control), composer);
    await page.keyboard.press('Escape');
    await expect(list).toBeHidden();
  }
});

const mainColumn = (page: Page) => page.locator('#agents-workspace');

/** The top of the part of the window New task is in. */
const paneTop = async (page: Page) => (await box(mainColumn(page))).y;

/** The controls of New task's box, and what each opens. */
const POPOVERS = [
  ['Add to message', 'menu', 'Add to message'],
  ['Prompt options', 'dialog', 'Prompt options'],
  ['Project: fixture/repository', 'dialog', 'Project'],
  ['Agent, model and reasoning', 'dialog', 'Agent, model and reasoning'],
] as const;

for (const size of [
  PHONE,
  { width: 390, height: 600 },
  // A phone with its keyboard up, and a phone on its side.
  { width: 390, height: 400 },
  { width: 844, height: 390 },
]) {
  test(`in a short window too, New task's popovers open under the box, which goes back afterwards (${size.width}x${size.height})`, async ({
    page,
  }) => {
    await page.setViewportSize(size);
    await newTask(page);
    const composer = messageBox(page);
    const top = await paneTop(page);
    const scrolled = () => mainColumn(page).evaluate((pane) => pane.scrollTop);
    for (const [control, role, name] of POPOVERS) {
      const button = page.getByRole('button', { name: control, exact: true });
      // As a reader does in a window that does not hold the whole box.
      await button.scrollIntoViewIfNeeded();
      const [before, scrolledBefore] = [await box(composer), await scrolled()];
      await button.click();
      const panel = page.getByRole(role, { name, exact: true });
      await expect(panel).toBeVisible();
      const { placed } = await expectUnderComposer(
        page,
        panel,
        name === 'Project' ? taskRow(page) : composer,
      );
      const risen = await box(composer);
      expect(risen.y).toBeLessThanOrEqual(before.y);
      // Its control stays in view, and of the box as much as leaves the popover its room.
      expect((await box(button)).y).toBeGreaterThanOrEqual(top);
      if (size.height >= 600) expect(risen.y).toBeGreaterThanOrEqual(top);
      const cut = await panel.evaluate((element) => element.scrollHeight - element.clientHeight);
      if (cut > 1) expect(placed.height).toBeGreaterThanOrEqual(158);
      await page.keyboard.press('Escape');
      await expect(panel).toBeHidden();
      await expect.poll(() => box(composer)).toEqual(before);
      expect(await scrolled()).toBe(scrolledBefore);
    }
    expect(await page.evaluate(() => document.documentElement.scrollTop)).toBe(0);
  });
}

test('a long project list leaves the task box in view in a short window', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 520 });
  // Registered last, so it answers before the one every test shares.
  await page.route('**/api/v1/agent/config', async (route) => {
    const config = await (await route.fetch()).json();
    const more = Array.from({ length: 30 }, (_, index) => `fixture/project-${index}`);
    await route.fulfill({ json: { ...config, repos: [...config.repos, ...more] } });
  });
  await newTask(page);
  const composer = messageBox(page);
  const before = await box(composer);
  await page.getByRole('button', { name: 'Project: fixture/repository' }).click();
  const projects = page.getByRole('dialog', { name: 'Project', exact: true });
  await expectUnderComposer(page, projects, taskRow(page));
  await expect(
    projects.getByRole('button', { name: 'fixture/project-1', exact: true }),
  ).toHaveCount(1);
  const risen = await box(composer);
  expect(risen.y).toBeLessThan(before.y);
  expect(risen.y).toBeGreaterThanOrEqual(await paneTop(page));
});

test('in a short window the command list opens under New task’s box, with the box in view', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 520 });
  const field = await newTask(page);
  const composer = messageBox(page);
  const before = await box(composer);
  await field.fill('/');
  const list = page.getByRole('listbox', { name: 'Commands' });
  await expect(list).toBeVisible();
  const [risen, placed] = [await box(composer), await box(list)];
  expect(placed.y).toBeGreaterThanOrEqual(risen.y + risen.height + GAP - 1);
  expect(risen.y).toBeGreaterThanOrEqual(await paneTop(page));
  await expectInWindow(page, list);
  await field.fill('');
  await expect(list).toBeHidden();
  await expect.poll(() => box(composer)).toEqual(before);
});

for (const [control, name] of [
  ['Agent, model and reasoning', 'Agent, model and reasoning'],
  ['Project: fixture/repository', 'Project'],
]) {
  test(`the command list still fits the window after a popover opened over it has closed (${name})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 520 });
    const field = await newTask(page);
    await field.fill('/');
    const list = page.getByRole('listbox', { name: 'Commands' });
    await expect(list).toBeVisible();
    // From the keyboard: the list lies over the project's row.
    await page.getByRole('button', { name: control }).press('Enter');
    const popover = page.getByRole('dialog', { name, exact: true });
    await expect(popover).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(popover).toBeHidden();
    // Longer than the box waits before it goes back.
    await page.waitForTimeout(400);
    await expect(list).toBeVisible();
    await expectInWindow(page, list);
  });
}

interface UnderBox {
  name: string;
  role: 'menu' | 'dialog' | 'listbox';
  show: (page: Page) => Promise<void>;
  /** What it holds once all of it has arrived. */
  held: (popover: Locator) => Locator;
}

const RUN_SETTINGS: UnderBox = {
  name: 'Agent, model and reasoning',
  role: 'dialog',
  show: (page) => page.getByRole('button', { name: 'Agent, model and reasoning' }).click(),
  held: (popover) => popover.getByRole('option', { name: 'fixture-model' }),
};
const PLUS_MENU: UnderBox = {
  name: 'Add to message',
  role: 'menu',
  show: (page) => page.getByRole('button', { name: 'Add to message' }).click(),
  held: (popover) => popover.getByRole('menuitem', { name: /Environment/ }),
};
const COMMANDS: UnderBox = {
  name: 'Commands',
  role: 'listbox',
  show: (page) => page.getByRole('textbox', { name: 'What shall we build?' }).fill('/'),
  held: (popover) => popover.getByRole('option').first(),
};
const PROJECT: UnderBox = {
  name: 'Project',
  role: 'dialog',
  show: (page) => page.getByRole('button', { name: 'Project: fixture/repository' }).click(),
  held: (popover) => popover.getByRole('button', { name: 'fixture/repository', exact: true }),
};
const UNDER_BOX: UnderBox[] = [PLUS_MENU, RUN_SETTINGS, PROJECT, COMMANDS];
const LYING_PHONE = { width: TALL_PHONE.height, height: TALL_PHONE.width };

/** `under` on New task: how to open it, and where it and the box are once both hold still. */
function underBox(page: Page, under: UnderBox) {
  const popover = page.getByRole(under.role, { name: under.name, exact: true });
  const places = async () => [await box(messageBox(page)), await box(popover)];
  return {
    places,
    open: async (size: { width: number; height: number }) => {
      await page.setViewportSize(size);
      await newTask(page);
      await under.show(page);
    },
    settled: async () => {
      await expect(under.held(popover)).toBeVisible();
      await still(messageBox(page));
      return places();
    },
  };
}

for (const under of UNDER_BOX) {
  test(`${under.name}, open while the window turns, is placed as if it had opened there`, async ({
    page,
  }) => {
    const { open, places, settled } = underBox(page, under);
    for (const [before, turned] of [
      [TALL_PHONE, LYING_PHONE],
      [LYING_PHONE, TALL_PHONE],
      // The box is near the top of its pane before it turns.
      [{ width: 390, height: 520 }, LYING_PHONE],
    ]) {
      await open(turned);
      const opened = await settled();
      await open(before);
      await settled();
      await page.setViewportSize(turned);
      // The window has its new size before the page hears of it and draws both in their new places.
      await expect.poll(places).toEqual(opened);
      expect(await settled()).toEqual(opened);
      await expectInWindow(page, messageBox(page));
      await expectInWindow(page, page.getByRole(under.role, { name: under.name, exact: true }));
    }
  });
}

for (const turns of [false, true]) {
  test(`run settings that arrive ${turns ? 'after the window has turned' : 'late'} are placed as if they had been there`, async ({
    page,
  }) => {
    const { open, settled } = underBox(page, RUN_SETTINGS);
    await open(LYING_PHONE);
    const opened = await settled();
    const parts = await holdParts(page, ['RunSettingsChoices']);
    await open(turns ? TALL_PHONE : LYING_PHONE);
    const panel = page.getByRole('dialog', { name: RUN_SETTINGS.name, exact: true });
    await expect(panel.getByText('Loading')).toBeVisible();
    if (turns) await page.setViewportSize(LYING_PHONE);
    await still(messageBox(page));
    parts.release();
    expect(await settled()).toEqual(opened);
  });
}

for (const chooses of [true, false]) {
  test(`projects that arrive under a press ${chooses ? 'leave the row under it to be chosen' : 'raise the box once it is over'}`, async ({
    page,
  }) => {
    // One project makes the box rise by less than it can, and the rest of them by all of that.
    const size = { width: 390, height: 600 };
    const { open, places, settled } = underBox(page, PROJECT);
    const panel = page.getByRole('dialog', { name: PROJECT.name, exact: true });
    const last = panel.getByRole('button', { name: 'fixture/z-project-9', exact: true });
    const more = Array.from({ length: 10 }, (_, index) => `fixture/z-project-${index}`);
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
    let all = true;
    await page.route('**/api/v1/agent/config', async (route) => {
      const config = await (await route.fetch()).json();
      const repos = all ? [...config.repos, ...more] : config.repos;
      const answer = { ...config, repos, repos_incomplete: !all, repos_reading: !all };
      await route.fulfill({ json: answer });
    });
    await open(size);
    await expect(last).toBeAttached();
    const whole = await settled();

    all = false;
    await newTask(page);
    await still(messageBox(page));
    const rest = await box(messageBox(page));
    await PROJECT.show(page);
    const few = await settled();
    expect(few[0].y).toBeGreaterThan(whole[0].y);
    const row = await box(panel.getByRole('button', { name: 'Scratch', exact: true }));
    // Near its end, where the next row would come.
    await page.mouse.move(row.x + 40, row.y + row.height - 4);
    await page.mouse.down();
    all = true;
    await expect(last).toBeAttached();
    await still(messageBox(page));
    expect((await places())[0]).toEqual(few[0]);
    if (chooses) {
      await page.mouse.up();
      await expect(page.getByRole('button', { name: 'Project: Scratch' })).toBeVisible();
      await expect(panel).toBeHidden();
      // At rest again.
      await expect.poll(() => box(messageBox(page))).toEqual(rest);
    } else {
      await page.mouse.move(row.x + 40, row.y - 20);
      await page.mouse.up();
      await expect.poll(places).toEqual(whole);
      expect(await settled()).toEqual(whole);
    }
  });
}

test('with a popover open, the box scrolls with the page', async ({ page }) => {
  const { open, places, settled } = underBox(page, PLUS_MENU);
  await open(LYING_PHONE);
  const [composer, menu] = await settled();
  await page.mouse.move(composer.x + composer.width / 2, composer.y + 20);
  for (let step = 0; step < 6; step += 1) await page.mouse.wheel(0, 10);
  await expect.poll(async () => (await places())[0].y).toBe(composer.y - 60);
  const [scrolled, moved] = await settled();
  expect(scrolled.y).toBe(composer.y - 60);
  expect(moved.y).toBe(menu.y - 60);
});

test('with the command list open, the box moves once for what comes over it', async ({ page }) => {
  const { open, settled } = underBox(page, COMMANDS);
  await open(LYING_PHONE);
  const [composer] = await settled();
  const seen = await messageBox(page).evaluate(async (element) => {
    const tops = new Set<number>();
    document.querySelector('h1')!.style.paddingTop = '60px';
    const started = performance.now();
    while (performance.now() - started < 500) {
      await new Promise(requestAnimationFrame);
      // Once the frame is drawn.
      await new Promise((resolve) => setTimeout(resolve));
      tops.add(element.getBoundingClientRect().top);
    }
    return [...tops];
  });
  expect(seen).toEqual([composer.y + 60]);
});

test('the box and the popover under it rise as one', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  // Short enough that the run settings need the box to rise by more than the 20px asked below.
  await page.setViewportSize({ width: 404, height: 500 });
  await newTask(page);
  const composer = messageBox(page);
  await still(composer);
  const before = await box(composer);
  // Every frame from the click on, as drawn.
  await page.evaluate(() => {
    const seen: { box: number; bottom: number; popover: number | null }[] = [];
    (window as Window & { seen?: typeof seen }).seen = seen;
    const look = () => {
      const around = document.querySelector('.ui-composer')!.getBoundingClientRect();
      const panel = document.querySelector<HTMLElement>(
        '[role="dialog"][aria-label="Agent, model and reasoning"]',
      );
      seen.push({
        box: around.top,
        bottom: around.bottom,
        popover: panel ? Number.parseFloat(panel.style.top) : null,
      });
      requestAnimationFrame(look);
    };
    requestAnimationFrame(look);
  });
  await page.getByRole('button', { name: 'Agent, model and reasoning' }).click();
  const panel = page.getByRole('dialog', { name: 'Agent, model and reasoning' });
  await expect(panel).toBeVisible();
  await expect.poll(async () => (await box(composer)).y).toBeLessThan(before.y - 20);
  await still(composer);
  await expectUnderComposer(page, panel);
  const frames = await page.evaluate(
    () =>
      (window as Window & { seen?: { box: number; bottom: number; popover: number | null }[] })
        .seen!,
  );
  const open = frames.filter((frame) => frame.popover !== null);
  expect(open.length).toBeGreaterThan(2);
  for (const frame of open) {
    expect(Math.abs(frame.popover! - frame.bottom - GAP)).toBeLessThan(1);
  }
  // It only rises: nothing pulls it back on the way.
  for (const [index, frame] of open.entries()) {
    if (index) expect(frame.box).toBeLessThanOrEqual(open[index - 1].box);
  }
});

for (const { size, control, role, name } of [
  {
    size: { width: 404, height: 560 },
    control: 'Add to message',
    role: 'menu',
    name: 'Add to message',
  },
  // Beside the run settings, which on a phone lie over the project's row.
  {
    size: { width: 1084, height: 440 },
    control: 'Project: fixture/repository',
    role: 'dialog',
    name: 'Project',
  },
] as const) {
  test(`a press beside an open popover keeps the box still until the click has landed (${name})`, async ({
    page,
  }) => {
    await page.setViewportSize(size);
    await newTask(page);
    const composer = messageBox(page);
    const rest = await box(composer);
    await page.getByRole('button', { name: 'Agent, model and reasoning' }).click();
    const settings = page.getByRole('dialog', { name: 'Agent, model and reasoning' });
    await expect(settings.getByRole('listbox')).toBeVisible();
    const risen = await box(composer);
    expect(risen.y).toBeLessThan(rest.y);
    const pressed = await box(page.getByRole('button', { name: control }));
    await page.mouse.move(pressed.x + pressed.width / 2, pressed.y + pressed.height / 2);
    await page.mouse.down();
    await expect(settings).toBeHidden();
    // Longer than the box waits before it goes back.
    await page.waitForTimeout(400);
    expect(await box(composer)).toEqual(risen);
    await page.mouse.up();
    const opened = page.getByRole(role, { name, exact: true });
    await expect(opened).toBeVisible();
    await expectUnderComposer(page, opened, name === 'Project' ? taskRow(page) : composer);
  });
}

for (const where of ['new task', 'task page'] as const) {
  test(`Prompt options opens beside the composer and moves nothing (${where})`, async ({
    page,
  }) => {
    await page.setViewportSize(LAPTOP);
    const field = where === 'new task' ? await newTask(page) : await taskPage(page);
    const composer = messageBox(page);
    const options = page.getByRole('button', { name: 'Prompt options' });
    const [composerBefore, optionsBefore] = [await box(composer), await box(options)];

    await options.click();
    const panel = page.getByRole('dialog', { name: 'Prompt options' });
    await expect(panel.getByRole('button', { name: 'Improve prompt' })).toBeVisible();
    expect(await box(composer)).toEqual(composerBefore);
    expect(await box(options)).toEqual(optionsBefore);
    const { placed } = await (where === 'new task'
      ? expectUnderComposer(page, panel)
      : expectAboveComposer(page, panel));
    expect(Math.abs(placed.x - optionsBefore.x)).toBeLessThan(1);
    expect(overlaps(placed, composerBefore)).toBe(false);
    expect(overlaps(placed, await box(field))).toBe(false);
    await expectInWindow(page, panel);

    const [x, y] = where === 'new task' ? [1064, 120] : [700, 300];
    await page.mouse.click(x, y);
    await expect(panel).toBeHidden();
    await expect(options).toHaveAttribute('aria-expanded', 'false');
  });
}

// Below, they may cover the project's row while the pointer rests on the button. Above, they would
// cover the text being written.
test('on New task the + and Prompt options tooltips show below, clear of the text', async ({
  page,
}) => {
  await page.setViewportSize(LAPTOP);
  const field = await newTask(page);
  await field.click();
  for (const name of ['Add to message', 'Prompt options']) {
    const button = page.getByRole('button', { name, exact: true });
    for (let press = 0; press < 8; press += 1) {
      if (await button.evaluate((element) => element === document.activeElement)) break;
      await page.keyboard.press('Tab');
    }
    await expect(button).toBeFocused();
    const tip = page.locator('[role="tooltip"]').filter({ hasText: name });
    await expect(tip).toBeVisible();
    const [tipBox, buttonBox] = [await box(tip), await box(button)];
    expect(tipBox.y).toBeGreaterThanOrEqual(buttonBox.y + buttonBox.height);
    expect(overlaps(tipBox, await box(field))).toBe(false);
  }
});

for (const [where, resting] of [
  ['new task', 3],
  ['task page', 1],
] as const) {
  test(`the box grows from ${resting} line(s) to eight, then scrolls, with no resize grip (${where})`, async ({
    page,
  }) => {
    await page.setViewportSize(LAPTOP);
    const field = where === 'new task' ? await newTask(page) : await taskPage(page);
    expect(await field.evaluate((element) => getComputedStyle(element).resize)).toBe('none');
    const lines = (count: number) =>
      Array.from({ length: count }, (_, index) => `line ${index + 1}`).join('\n');
    const height = () => field.evaluate((element) => element.getBoundingClientRect().height);
    const scrolls = () => field.evaluate((element) => element.scrollHeight > element.clientHeight);

    const rest = await height();
    expect(rest).toBeCloseTo(resting * LINE + (where === 'new task' ? 24 : 16), 0);
    for (const count of [1, 3, 5, 8]) {
      await field.fill(lines(count));
      expect(await height()).toBeCloseTo(rest + (Math.max(count, resting) - resting) * LINE, 0);
      expect(await scrolls()).toBe(false);
    }
    await field.fill(lines(12));
    expect(await height()).toBeCloseTo(rest + (8 - resting) * LINE, 0);
    expect(await scrolls()).toBe(true);
    await field.fill('');
    expect(await height()).toBeCloseTo(rest, 0);
  });
}

test('the box eases its height over 160ms, and at once with reduced motion', async ({ page }) => {
  await page.setViewportSize(LAPTOP);
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  const field = await newTask(page);
  const motion = () =>
    field.evaluate((element) => {
      const style = getComputedStyle(element);
      return `${style.transitionProperty} ${style.transitionDuration}`;
    });
  expect(await motion()).toBe('height 0.16s');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  expect(await motion()).toMatch(/ 0s$/);
});

const REPRODUCTION = {
  avatar: null,
  suggestions: [
    {
      id: 'reproduction',
      title: 'Include a failure reproduction',
      reason: '2 recent requests mentioned failures without reproduction steps.',
      action:
        'Provide the triggering input, steps to reproduce, and expected versus actual behavior.',
      count: 2,
    },
  ],
};
const NOTE = '2 recent requests mentioned failures without reproduction steps.';

test('a suggestion chip starts its part of the request in the box, once', async ({ page }) => {
  await page.setViewportSize(LAPTOP);
  await page.route('**/api/v1/agent/insights', (route) => route.fulfill({ json: REPRODUCTION }));
  const field = await newTask(page);
  await field.fill('Fix the login error');
  const chip = page.getByRole('button', { name: 'Include a failure reproduction' });
  await expect(chip).toBeInViewport({ ratio: 1 });
  const note = page.locator('[data-suggestion-note]');
  await expect(note).toHaveText('Suggested from your recent requests');
  const [chipAt, noteAt] = [await box(chip), await box(note)];
  await chip.hover();
  await expect(note).toContainText(NOTE);
  expect(await box(note)).toEqual(noteAt);
  expect(await box(chip)).toEqual(chipAt);
  await chip.click();
  await expect(field).toHaveValue('Fix the login error\nSteps to reproduce: ');
  await expect(field).toBeFocused();
  await chip.click();
  await expect(field).toHaveValue('Fix the login error\nSteps to reproduce: ');
  await page.keyboard.type('open /login');
  await expect(field).toHaveValue('Fix the login error\nSteps to reproduce: open /login');
});

test('under a long draft the chip’s words are in view, with the caret after them', async ({
  page,
}) => {
  await page.setViewportSize(LAPTOP);
  await page.route('**/api/v1/agent/insights', (route) => route.fulfill({ json: REPRODUCTION }));
  const field = await newTask(page);
  const draft = Array.from({ length: 20 }, (_, index) => `step ${index + 1}`).join('\n');
  await field.fill(draft);
  await field.evaluate((element) => (element.scrollTop = 0));
  await page.getByRole('button', { name: 'Include a failure reproduction' }).click();
  await expect(field).toBeFocused();
  await expect(field).toHaveValue(`${draft}\nSteps to reproduce: `);
  const state = await field.evaluate((element: HTMLTextAreaElement) => ({
    caret: [element.selectionStart, element.selectionEnd],
    length: element.value.length,
    hidden: element.scrollHeight - element.clientHeight - element.scrollTop,
  }));
  expect(state.caret).toEqual([state.length, state.length]);
  expect(state.hidden).toBeLessThanOrEqual(1);
  await expect(field).toBeInViewport();
});

test.describe('on a touch screen', () => {
  test.use({ hasTouch: true });

  test('a chip’s reason and advice show under the chips once it is tapped', async ({ page }) => {
    await page.setViewportSize(PHONE);
    await page.route('**/api/v1/agent/insights', (route) => route.fulfill({ json: REPRODUCTION }));
    const field = await newTask(page);
    const region = page.getByRole('region', { name: 'Suggestions for your next request' });
    await expect(region.getByText(NOTE, { exact: false })).toBeHidden();
    const note = region.locator('[data-suggestion-note]');
    await expect(note).toHaveText('Suggested from your recent requests');
    const chip = page.getByRole('button', { name: 'Include a failure reproduction' });
    await chip.tap();
    await expect(field).toHaveValue('Steps to reproduce: ');
    await expect(region.getByText(NOTE, { exact: false }).last()).toBeVisible();
    await expect(note).toContainText(NOTE);
  });
});

for (const size of [LAPTOP, PHONE]) {
  test(`the MCP and SSH lists fit the + menu, a long name and all (${size.width}x${size.height})`, async ({
    page,
  }) => {
    const long = 'Production observability and incident response server for the payments team';
    await page.route('**/api/v1/agent/mcp/connections', (route) =>
      route.fulfill({ json: { connections: [mcpConnection(long)], templates: [] } }),
    );
    await page.route('**/api/v1/agent/ssh-servers', (route) =>
      route.fulfill({ json: { configured: true, servers: [sshServer(long)] } }),
    );
    await page.setViewportSize(size);
    await newTask(page);
    for (const [row, name] of [
      [/MCP servers/, 'MCP servers'],
      [/SSH servers/, 'SSH servers'],
    ] as const) {
      await page.getByRole('button', { name: 'Add to message' }).click();
      await page.getByRole('menuitem', { name: row }).click();
      const panel = page.getByRole('dialog', { name });
      const toggle = panel.getByRole('switch', { name: long });
      await expect(toggle).toBeVisible();
      expect(Math.abs((await box(panel)).width - 280)).toBeLessThan(1);
      await expectInWindow(page, panel);
      const spill = await panel.evaluate((element) => {
        const outer = element.getBoundingClientRect();
        return [...element.querySelectorAll<HTMLElement>('button, input, a, li, [role="switch"]')]
          .filter((inner) => {
            const rect = inner.getBoundingClientRect();
            return (
              rect.width > 0 && (rect.left < outer.left - 0.5 || rect.right > outer.right + 0.5)
            );
          })
          .map((inner) => inner.outerHTML.slice(0, 60));
      });
      expect(spill).toEqual([]);
      expect(await panel.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
      await expect(toggle).toBeInViewport({ ratio: 1 });
      await expect(panel.getByRole('button', { name: /Back/ })).toBeInViewport({ ratio: 1 });
      await expect(panel.getByRole('searchbox')).toHaveCount(0);
      await page.keyboard.press('Escape');
      await page.keyboard.press('Escape');
      await expect(panel).toBeHidden();
    }
  });
}

test('the MCP list has a search field from six servers on, and offers adding one at none', async ({
  page,
}) => {
  await page.setViewportSize(LAPTOP);
  let count = 0;
  await page.route('**/api/v1/agent/mcp/connections', (route) =>
    route.fulfill({
      json: {
        connections: Array.from({ length: count }, (_, index) => ({
          ...mcpConnection(`Server ${index + 1}`),
          id: index + 1,
        })),
        templates: [],
      },
    }),
  );
  const openList = async () => {
    await newTask(page);
    await page.getByRole('button', { name: 'Add to message' }).click();
    await page.getByRole('menuitem', { name: /MCP servers/ }).click();
    return page.getByRole('dialog', { name: 'MCP servers' });
  };

  let panel = await openList();
  await expect(panel.getByRole('link', { name: 'Add MCP server' })).toBeInViewport({ ratio: 1 });
  await expect(panel.getByRole('searchbox')).toHaveCount(0);
  await expectInWindow(page, panel);

  count = 6;
  panel = await openList();
  await expect(panel.getByRole('switch')).toHaveCount(6);
  await expect(panel.getByRole('searchbox')).toBeFocused();
  await expect(panel.getByRole('searchbox')).toBeInViewport({ ratio: 1 });
  await expect(panel.getByRole('link', { name: 'Add MCP server' })).toBeInViewport({ ratio: 1 });
  await expectInWindow(page, panel);
});

test('focus moves from Back to the first server once a slow MCP list has loaded', async ({
  page,
}) => {
  let answer = () => {};
  const held = new Promise<void>((resolve) => (answer = resolve));
  await page.route('**/api/v1/agent/mcp/connections', async (route) => {
    await held;
    await route.fulfill({ json: { connections: [mcpConnection('Slow')], templates: [] } });
  });
  await newTask(page);
  await page.getByRole('button', { name: 'Add to message' }).click();
  await page.getByRole('menuitem', { name: /MCP servers/ }).click();
  const panel = page.getByRole('dialog', { name: 'MCP servers' });
  await expect(panel.getByRole('button', { name: /Back/ })).toBeFocused();
  answer();
  await expect(panel.getByRole('switch', { name: 'Slow' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('menuitem', { name: /MCP servers/ })).toBeFocused();
});

test.describe('a picker opened from the keyboard before its list is downloaded', () => {
  const control = (page: Page) =>
    page.getByRole('button', { name: 'Model for this run', exact: true });
  const popup = (page: Page) =>
    page.getByRole('dialog', { name: 'Model for this run', exact: true });
  const list = (page: Page) => popup(page).locator('[role="combobox"], [role="listbox"]').first();

  test('holds focus, and gives it to the list', async ({ page }) => {
    const parts = await holdParts(page, ['PickerList']);
    await taskPage(page);
    await control(page).press('Enter');
    await expect(popup(page).getByText('Loading')).toBeVisible();
    await expect(popup(page)).toBeFocused();
    await expect(popup(page)).toHaveAccessibleDescription('Loading…');
    await page.keyboard.press('Space');
    await page.keyboard.press('Enter');
    await expect(popup(page)).toBeFocused();
    parts.release();
    await expect(list(page)).toBeFocused();
    await expect(popup(page)).toHaveAccessibleDescription('');
    await page.keyboard.press('Escape');
    await expect(popup(page)).toBeHidden();
    await expect(control(page)).toBeFocused();
  });

  test('closes for a reader who tabs on, and takes no focus back', async ({ page }) => {
    const parts = await holdParts(page, ['PickerList']);
    await taskPage(page);
    await control(page).press('Enter');
    await expect(popup(page)).toBeFocused();
    await page.keyboard.press('Tab');
    const next = page.getByRole('button', { name: 'Reasoning for this run', exact: true });
    await expect(next).toBeFocused();
    await expect(popup(page)).toBeHidden();
    const arrived = page.waitForResponse((response) =>
      part('PickerList').some((file) => response.url().endsWith(file)),
    );
    parts.release();
    await arrived;
    await page.waitForTimeout(300);
    await expect(next).toBeFocused();
    await expect(popup(page)).toBeHidden();
  });

  test('has Retry in reach when the download fails', async ({ page }) => {
    const parts = await holdParts(page, ['PickerList']);
    parts.refuse(true);
    await taskPage(page);
    // The page's own download: one that came later would bring the list with no Retry pressed.
    await parts.refusal;
    await control(page).press('Enter');
    await expect(popup(page).getByRole('alert')).toContainText('could not be loaded');
    await expect(popup(page)).toBeFocused();
    await expect(popup(page)).toHaveAccessibleDescription(/could not be loaded/);
    await page.keyboard.press('Tab');
    const retry = popup(page).getByRole('button', { name: 'Retry' });
    await expect(retry).toBeFocused();
    // Refused once more: Retry keeps focus.
    await page.keyboard.press('Enter');
    await expect(popup(page).getByRole('alert')).toContainText('could not be loaded');
    await expect(retry).toBeFocused();
    parts.refuse(false);
    parts.release();
    await page.keyboard.press('Enter');
    await expect(list(page)).toBeFocused();
    await expect(popup(page).getByRole('option').first()).toBeVisible();
  });
});

for (const [name, file] of [
  ['MCP servers', 'McpSubmenu'],
  ['SSH servers', 'SshSubmenu'],
]) {
  test(`${name} opened before the list is downloaded keep focus in the menu`, async ({ page }) => {
    await page.route('**/api/v1/agent/mcp/connections', (route) =>
      route.fulfill({ json: { connections: [mcpConnection('Mine')], templates: [] } }),
    );
    await page.route('**/api/v1/agent/ssh-servers', (route) =>
      route.fulfill({ json: { configured: true, servers: [sshServer('Mine')] } }),
    );
    const parts = await holdParts(page, [file]);
    await newTask(page);
    await page.getByRole('button', { name: 'Add to message' }).click();
    await page.getByRole('menuitem', { name: new RegExp(name) }).click();
    const panel = page.getByRole('dialog', { name });
    await expect(panel.getByText('Loading')).toBeVisible();
    await expect(panel).toHaveAccessibleDescription('Loading…');
    await expect(panel.getByRole('button', { name: /Back/ })).toBeFocused();
    parts.release();
    await expect(panel.getByRole('switch', { name: 'Mine' })).toBeFocused();
    await expect(panel).toHaveAccessibleDescription('');
    await page.keyboard.press('Escape');
    await expect(page.getByRole('menuitem', { name: new RegExp(name) })).toBeFocused();
  });
}

test('in a window too short beside a task’s composer, Prompt options opens over it, on screen', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1084, height: 280 });
  const field = await taskPage(page);
  await field.fill(Array.from({ length: 8 }, (_, index) => `line ${index + 1}`).join('\n'));
  const composer = messageBox(page);
  await composer.evaluate((element) => element.scrollIntoView({ block: 'center' }));
  const around = await box(composer);
  // Less than the panel needs over it, and nothing under it.
  expect(around.y).toBeLessThan(110);
  expect(around.y + around.height).toBeGreaterThan(230);
  await page.getByRole('button', { name: 'Prompt options' }).click();
  const panel = page.getByRole('dialog', { name: 'Prompt options' });
  await expect(panel.getByRole('button', { name: 'Improve prompt' })).toBeInViewport({ ratio: 1 });
  await expectInWindow(page, panel);
  expect(overlaps(await box(panel), around)).toBe(true);
});

function mcpConnection(label: string) {
  return {
    id: 7,
    label,
    template: null,
    transport: 'streamable-http',
    location: 'remote',
    url: 'https://mcp.example.com/mcp',
    argv: [],
    auth_kind: 'none',
    status: 'active',
    enabled: true,
    error_kind: 'none',
    error_detail: null,
    account_label: null,
    has_credential: false,
    secret_hint: null,
    config_revision: 1,
    authorization_epoch: 1,
    server_name: null,
    server_version: null,
    protocol_version: null,
    tool_count: 3,
    resource_count: 0,
    prompt_count: 0,
  };
}

function sshServer(name: string) {
  return {
    id: 'assh/7',
    name,
    description: '',
    address: 'payments-observability-and-incident-response.example.com',
    port: 2222,
    username: 'deploy',
    status: 'ready',
    pinned_address: null,
    host_key: { type: 'ssh-ed25519', fingerprint: 'SHA256:fixture' },
    scan: null,
    public_key: 'ssh-ed25519 AAAA fixture',
    install_command: 'echo fixture',
    pending_public_key: null,
    pending_install_command: null,
    last_check_at: null,
    last_check_error: null,
    last_check_message: null,
    revision: 1,
    created_at: '2026-10-17T00:00:00Z',
    updated_at: '2026-10-17T00:00:00Z',
  };
}
