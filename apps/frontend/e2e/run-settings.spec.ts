import { type Page } from '@playwright/test';
import { agentConfig, offers } from './modelConnectionFixtures';
import { expect, test } from './network-change';

// New task's run settings: one panel under the composer holds the agents as
// a list, the models beside them as one list to search, and the reasoning
// level as segments under both, with nothing in it opening a layer of its own. A model is two
// clicks away, the keyboard reaches every choice, and Escape hands focus
// back to the chip. The fixture serves every API response.

const LAPTOP = { width: 1084, height: 685 };
const PHONE = { width: 404, height: 685 };
const CHIP = 'Agent, model and reasoning';
const CONNECTION = `mconn_${'d'.repeat(32)}`;
const MODELS = [
  'model-a',
  'model-b',
  'model-c',
  'deepseek-v4-flash',
  'glm-5.3',
  'kimi-k2.7',
  'qwen-next',
  'minimax-m3',
];

test.beforeEach(async ({ page, request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const offered = offers(Object.fromEntries(MODELS.map((model) => [model, ['claude-code']])));
  // One model whose provider declares its levels, so Reasoning has segments.
  offered.model_efforts['model-a'] = {
    'claude-code': { status: 'supported', levels: ['low', 'high'], reason: 'not_read' },
  };
  await page.route('**/api/v1/agent/config', (route) =>
    route.fulfill({
      json: agentConfig({
        repos: ['fixture/repository'],
        runtimes: ['claude-code', 'codex'],
        default_model: 'model-a',
        default_model_connection_id: CONNECTION,
        model_connections_enabled: true,
        model_connections: [
          { id: CONNECTION, name: 'Fixture provider', models: MODELS, ...offered },
        ],
        subscription_sources: [
          {
            id: 'sub_claude-code',
            name: 'Claude',
            agent: 'Claude Code',
            models: ['opus'],
            model_runtimes: { opus: ['claude-code'] },
            model_efforts: {},
          },
        ],
        github_connected: true,
        github_install_url: null,
      }),
    }),
  );
});

test.afterEach(async ({ request }) => {
  const state = await (await request.get('/__fixture/state')).json();
  expect(state.unknown).toEqual([]);
  expect(state.creates).toEqual([]);
});

async function arrive(page: Page) {
  await page.goto('/?repo=fixture%2Frepository');
  const chip = page.getByRole('button', { name: CHIP });
  await expect(chip).toHaveAccessibleDescription(/^Claude Code · model-a · Auto$/);
  return chip;
}

for (const [name, viewport] of [
  ['a laptop', LAPTOP],
  ['a phone', PHONE],
] as const) {
  test(`one panel holds the agent, the models and the reasoning level, on ${name}`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    const chip = await arrive(page);
    await chip.click();

    const panel = page.getByRole('dialog', { name: CHIP });
    await expect(panel).toBeInViewport({ ratio: 1 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      viewport.width,
    );
    const models = panel.getByRole('listbox', { name: 'Model', exact: true });
    const reasoning = panel.getByRole('radiogroup', { name: 'Reasoning', exact: true });
    // On a laptop the agents on the left and the models beside them; on a
    // phone the agents in one row over the models, which keep the panel's
    // width. The level is under both; all inside the panel.
    const parts = ['agent', 'model', 'reasoning'].map((name) =>
      panel.locator(`[data-run-setting="${name}"]`),
    );
    const boxes = await Promise.all(parts.map((part) => part.boundingBox()));
    const outer = (await panel.boundingBox())!;
    for (const box of boxes) {
      expect(box!.x).toBeGreaterThanOrEqual(outer.x);
      expect(box!.x + box!.width).toBeLessThanOrEqual(outer.x + outer.width + 0.5);
    }
    const composer = (await page.locator('.ui-composer').boundingBox())!;
    if (viewport === LAPTOP) {
      expect(boxes[0]!.x + boxes[0]!.width).toBeLessThanOrEqual(boxes[1]!.x + 0.5);
      expect(Math.abs(boxes[0]!.y - boxes[1]!.y)).toBeLessThan(1);
      // The models take the wider column, and the panel is under the composer.
      expect(boxes[1]!.width).toBeGreaterThan(boxes[0]!.width);
      expect(Math.abs(outer.y - (composer.y + composer.height) - 8)).toBeLessThan(1);
    } else {
      expect(boxes[0]!.y + boxes[0]!.height).toBeLessThanOrEqual(boxes[1]!.y + 0.5);
      expect(Math.abs(boxes[1]!.width - outer.width)).toBeLessThan(3);
      // One row of agents, however many.
      expect(boxes[0]!.height).toBeLessThanOrEqual(64);
    }
    expect(boxes[0]!.y + boxes[0]!.height).toBeLessThanOrEqual(boxes[2]!.y + 0.5);
    expect(boxes[1]!.y + boxes[1]!.height).toBeLessThanOrEqual(boxes[2]!.y + 0.5);
    await expect(reasoning).toBeInViewport({ ratio: 1 });
    // The list keeps room for several models, and scrolls inside itself.
    expect(boxes[1]!.height).toBeGreaterThanOrEqual(160);
    await expect(models.getByRole('option')).toHaveCount(MODELS.length + 1);
    // Nothing in the panel opens a layer over it.
    await expect(panel.locator('[aria-haspopup]')).toHaveCount(0);
    await expect(panel.getByRole('searchbox')).toHaveCount(0);
    await expect(panel.getByRole('combobox', { name: 'Search…' })).toBeVisible();

    // Each source's label is in sentence case; a plan's says its state, and how
    // its sign-in works on hover.
    const plan = models.getByRole('group', { name: 'Your Claude plan' });
    const label = plan.locator('[role="presentation"]');
    await expect(label).toHaveText('Your Claude plan· Sign in to use');
    expect(await label.evaluate((element) => getComputedStyle(element).textTransform)).toBe('none');
    await expect(label).toHaveAttribute('title', /sign in/i);
    await expect(plan.getByRole('option', { name: 'opus', exact: true })).toHaveAttribute(
      'title',
      /sign in/i,
    );
    await page.screenshot({ path: info.outputPath(`run-settings-${viewport.width}.png`) });

    await page.keyboard.press('Escape');
    await expect(panel).toHaveCount(0);
    await expect(chip).toBeFocused();
  });
}

// Choosing an agent can move the composer with no change to its size: a
// notice arrives under it and the page centres again. The panel once stayed
// where it was, over the box, and in a window this short it went above the
// box and stayed there.
for (const motion of ['reduce', 'no-preference'] as const) {
  test(`the panel stays under the composer when choosing an agent moves the box (motion: ${motion})`, async ({
    page,
  }) => {
    await page.emulateMedia({ reducedMotion: motion });
    await page.setViewportSize({ width: 1400, height: 640 });
    const chip = await arrive(page);
    await chip.click();
    const panel = page.getByRole('dialog', { name: CHIP });
    await expect(panel).toBeVisible();
    const gap = async () => {
      const composer = (await page.locator('.ui-composer').boundingBox())!;
      const placed = (await panel.boundingBox())!;
      return Math.round(placed.y - (composer.y + composer.height));
    };
    await expect.poll(gap).toBe(8);
    await panel
      .getByRole('radiogroup', { name: 'Agent' })
      .getByText('Codex', { exact: true })
      .click();
    await expect(chip).toHaveAccessibleDescription(/^Codex · /);
    await expect.poll(gap).toBe(8);
    // And it is still there once the page has settled.
    await page.waitForTimeout(500);
    expect(await gap()).toBe(8);
    await expect(panel).toBeInViewport({ ratio: 1 });
  });
}

test('a model is two clicks away, and the panel stays for the next choice', async ({ page }) => {
  await page.setViewportSize(LAPTOP);
  const chip = await arrive(page);
  await chip.click();
  const panel = page.getByRole('dialog', { name: CHIP });
  await panel.getByRole('option', { name: 'model-c', exact: true }).click();
  await expect(chip).toHaveAccessibleDescription(/^Claude Code · model-c · Auto$/);
  await expect(panel).toBeVisible();
  // model-c declares no levels, so Auto is the only one offered.
  await expect(panel.getByRole('radiogroup', { name: 'Reasoning' }).getByRole('radio')).toHaveCount(
    1,
  );
  // A press on text that is not a control leaves the panel open.
  await panel.locator('[data-run-setting="reasoning"] span[aria-hidden]').click();
  await expect(panel).toBeVisible();
  await panel.getByRole('option', { name: 'model-a', exact: true }).click();
  await panel.getByText('High', { exact: true }).click();
  await expect(chip).toHaveAccessibleDescription(/^Claude Code · model-a · High$/);
  await panel
    .getByRole('radiogroup', { name: 'Agent' })
    .getByText('Codex', { exact: true })
    .click();
  await expect(chip).toHaveAccessibleDescription(/^Codex · /);
});

test('the keyboard searches, moves and chooses in the list, and Escape hands focus back', async ({
  page,
}) => {
  await page.setViewportSize(LAPTOP);
  const chip = await arrive(page);
  await chip.focus();
  await page.keyboard.press('Enter');
  const panel = page.getByRole('dialog', { name: CHIP });
  const models = panel.getByRole('listbox', { name: 'Model', exact: true });
  // A long list opens on its search field, which names the highlight.
  const search = panel.getByRole('combobox', { name: 'Search…' });
  await expect(search).toBeFocused();
  await expect(models).not.toHaveAttribute('aria-activedescendant');
  const active = () => search.getAttribute('aria-activedescendant');
  const chosen = await panel
    .getByRole('option', { name: 'model-a', exact: true })
    .getAttribute('id');
  expect(await active()).toBe(chosen);
  await page.keyboard.press('ArrowDown');
  const next = await panel.getByRole('option', { name: 'model-b', exact: true }).getAttribute('id');
  expect(await active()).toBe(next);

  // Typing searches, and Enter takes the first that fits.
  await page.keyboard.type('kim');
  await expect(search).toHaveValue('kim');
  await expect(models.getByRole('option')).toHaveText(['kimi-k2.7']);
  await page.keyboard.press('Enter');
  await expect(chip).toHaveAccessibleDescription(/^Claude Code · kimi-k2\.7 · Auto$/);

  // The arrow keys move between agents without choosing one; Space chooses.
  await page.keyboard.press('Shift+Tab');
  const claude = panel.getByRole('radio', { name: 'Claude Code', exact: true });
  const codex = panel.getByRole('radio', { name: 'Codex', exact: true });
  await expect(claude).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(codex).toBeFocused();
  await expect(claude).toBeChecked();
  await expect(chip).toHaveAccessibleDescription(/^Claude Code · /);
  await page.keyboard.press('Space');
  await expect(codex).toBeChecked();
  await expect(chip).toHaveAccessibleDescription(/^Codex · /);

  await page.keyboard.press('Escape');
  await expect(panel).toHaveCount(0);
  await expect(chip).toBeFocused();
});
