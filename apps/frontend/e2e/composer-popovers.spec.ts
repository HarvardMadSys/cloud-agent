import { type Locator, type Page } from '@playwright/test';
import { overlaps, state } from './fixture';
import { expect, test } from './network-change';

// Every popover opens under the box, on its control's side, where the box has 160px of room under
// it or the popover is shorter than the room; above it otherwise. On a phone the run settings panel
// asks for room for 180px of models.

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

async function expectUnderComposer(page: Page, panel: Locator) {
  const composer = await box(page.locator('.ui-composer'));
  const placed = await box(panel);
  expect(Math.abs(placed.y - (composer.y + composer.height) - GAP)).toBeLessThan(1);
  await expectInWindow(page, panel);
  return { composer, placed };
}

async function expectAboveComposer(page: Page, panel: Locator) {
  const composer = await box(page.locator('.ui-composer'));
  const placed = await box(panel);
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
    const composerBefore = await box(page.locator('.ui-composer'));

    const project = page.getByRole('button', { name: 'Project: fixture/repository' });
    await project.click();
    const projects = page.getByRole('dialog', { name: 'Project', exact: true });
    await expect(projects.getByRole('searchbox')).toBeFocused();
    let { composer, placed } = await expectUnderComposer(page, projects);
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
    expect(await box(page.locator('.ui-composer'))).toEqual(composerBefore);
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

for (const size of [DESKTOP, LAPTOP, PHONE, { width: 1084, height: 520 }]) {
  test(`the + menu is 280px wide on its button and in the window, its last row in reach (${size.width}x${size.height})`, async ({
    page,
  }) => {
    await page.setViewportSize(size);
    await newTask(page);
    const composer = page.locator('.ui-composer');
    const before = await box(composer);
    const plus = page.getByRole('button', { name: 'Add to message' });
    await plus.click();
    const menu = page.getByRole('menu', { name: 'Add to message' });
    await expect(menu).toBeVisible();
    const placed = await box(menu);
    expect(Math.abs(placed.width - 280)).toBeLessThan(1);
    expect(Math.abs(placed.x - (await box(plus)).x)).toBeLessThan(1);
    await expectInWindow(page, menu);
    expect(await box(composer)).toEqual(before);

    if (size === DESKTOP || size === LAPTOP) {
      await expectUnderComposer(page, menu);
      expect(overlaps(placed, before)).toBe(false);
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

for (const where of ['new task', 'task page'] as const) {
  test(`Prompt options opens beside the composer and moves nothing (${where})`, async ({
    page,
  }) => {
    await page.setViewportSize(LAPTOP);
    const field = where === 'new task' ? await newTask(page) : await taskPage(page);
    const composer = page.locator('.ui-composer');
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

test('on New task the + and Prompt options tooltips show below, clear of the text and the row', async ({
  page,
}) => {
  await page.setViewportSize(LAPTOP);
  const field = await newTask(page);
  const project = page.getByRole('button', { name: 'Project: fixture/repository' });
  const branch = page.getByLabel('Branch');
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
    expect(overlaps(tipBox, await box(project))).toBe(false);
    expect(overlaps(tipBox, await box(branch))).toBe(false);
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
  focus_areas: [],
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

test('in a window too short beside the composer, Prompt options opens over it, on screen', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1084, height: 360 });
  const field = await newTask(page);
  await field.fill(Array.from({ length: 8 }, (_, index) => `line ${index + 1}`).join('\n'));
  const composer = page.locator('.ui-composer');
  await composer.evaluate((element) => element.scrollIntoView({ block: 'center' }));
  const around = await box(composer);
  expect(around.y).toBeLessThan(70);
  expect(around.y + around.height).toBeGreaterThan(300);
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
    expires_at: null,
    config_revision: 1,
    authorization_epoch: 1,
    capability_revision: 1,
    server_name: null,
    server_version: null,
    protocol_version: null,
    tool_count: 3,
    resource_count: 0,
    prompt_count: 0,
    support: {},
    created_at: null,
    updated_at: null,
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
