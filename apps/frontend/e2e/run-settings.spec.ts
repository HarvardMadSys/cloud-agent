import { type Page } from '@playwright/test';
import { holdParts } from './buildParts';
import { agentConfig, offers } from './modelConnectionFixtures';
import { messageBox, state } from './fixture';
import { expect, test } from './network-change';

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

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const offered = offers(Object.fromEntries(MODELS.map((model) => [model, ['claude-code']])));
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
  const seen = await state(request);
  expect(seen.unknown).toEqual([]);
  expect(seen.creates).toEqual([]);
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
    // A click may come before the page was idle, and so before the panel is whole.
    await expect(models).toBeVisible();
    const parts = ['agent', 'model', 'reasoning'].map((name) =>
      panel.locator(`[data-run-setting="${name}"]`),
    );
    const boxes = await Promise.all(parts.map((part) => part.boundingBox()));
    const outer = (await panel.boundingBox())!;
    for (const box of boxes) {
      expect(box!.x).toBeGreaterThanOrEqual(outer.x);
      expect(box!.x + box!.width).toBeLessThanOrEqual(outer.x + outer.width + 0.5);
    }
    const composer = (await messageBox(page).boundingBox())!;
    if (viewport === LAPTOP) {
      expect(boxes[0]!.x + boxes[0]!.width).toBeLessThanOrEqual(boxes[1]!.x + 0.5);
      expect(Math.abs(boxes[0]!.y - boxes[1]!.y)).toBeLessThan(1);
      expect(boxes[1]!.width).toBeGreaterThan(boxes[0]!.width);
      expect(Math.abs(outer.y - (composer.y + composer.height) - 8)).toBeLessThan(1);
    } else {
      expect(boxes[0]!.y + boxes[0]!.height).toBeLessThanOrEqual(boxes[1]!.y + 0.5);
      expect(Math.abs(boxes[1]!.width - outer.width)).toBeLessThan(3);
      expect(boxes[0]!.height).toBeLessThanOrEqual(64);
    }
    expect(boxes[0]!.y + boxes[0]!.height).toBeLessThanOrEqual(boxes[2]!.y + 0.5);
    expect(boxes[1]!.y + boxes[1]!.height).toBeLessThanOrEqual(boxes[2]!.y + 0.5);
    await expect(reasoning).toBeInViewport({ ratio: 1 });
    expect(boxes[1]!.height).toBeGreaterThanOrEqual(160);
    await expect(models.getByRole('option')).toHaveCount(MODELS.length + 1);
    await expect(panel.locator('[aria-haspopup]')).toHaveCount(0);
    await expect(panel.getByRole('searchbox')).toHaveCount(0);
    await expect(panel.getByRole('combobox', { name: 'Search…' })).toBeVisible();

    const plan = models.getByRole('group', { name: 'Your Claude plan' });
    const label = plan.locator('[role="presentation"]');
    await expect(label).toHaveText('Your Claude plan· Per-task sign-in');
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
      const composer = (await messageBox(page).boundingBox())!;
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

for (const touch of [false, true]) {
  test.describe(touch ? 'on a touch screen' : 'with a mouse', () => {
    test.use({ hasTouch: touch, isMobile: touch });

    test('the search field is inset alike on every side, holds the one focus ring, and Reasoning is level with its levels', async ({
      page,
    }) => {
      await page.setViewportSize(touch ? PHONE : LAPTOP);
      const chip = await arrive(page);
      await chip.click();
      const panel = page.getByRole('dialog', { name: CHIP });
      const search = panel.getByRole('combobox', { name: 'Search…' });
      await expect(search).toBeFocused();
      const drawn = await panel.evaluate((root) => {
        const rect = (element: Element | null | undefined) => element!.getBoundingClientRect();
        const middle = (element: Element | null | undefined) =>
          rect(element).top + rect(element).height / 2;
        const column = rect(root.querySelector('[data-run-setting="model"]'));
        const field = rect(root.querySelector('[data-search-field]'));
        const reasoning = root.querySelector('[data-run-setting="reasoning"]');
        const selected = getComputedStyle(root.querySelector('[aria-selected="true"]')!);
        return {
          insets: [field.top - column.top, field.left - column.left, column.right - field.right],
          // What the highlight draws on the chosen model: the tint of any row.
          highlight: selected.backgroundColor,
          ring: selected.getPropertyValue('--tw-ring-shadow').trim(),
          label: middle(reasoning?.querySelector('span')),
          level: middle(reasoning?.querySelector('label')),
        };
      });
      expect(drawn.insets.map(Math.round)).toEqual([6, 6, 6]);
      expect(drawn.highlight).toBe('rgb(240, 240, 243)');
      expect(drawn.ring).toBe('0 0 #0000');
      expect(Math.abs(drawn.label - drawn.level)).toBeLessThan(0.6);
    });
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
  await expect(panel.getByRole('radiogroup', { name: 'Reasoning' }).getByRole('radio')).toHaveCount(
    1,
  );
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

  await page.keyboard.type('kim');
  await expect(search).toHaveValue('kim');
  await expect(models.getByRole('option')).toHaveText(['kimi-k2.7']);
  await page.keyboard.press('Enter');
  await expect(chip).toHaveAccessibleDescription(/^Claude Code · kimi-k2\.7 · Auto$/);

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

test('a panel opened before its models are downloaded says so, then moves focus on to them', async ({
  page,
}) => {
  await page.setViewportSize(LAPTOP);
  const parts = await holdParts(page, ['RunSettingsChoices']);
  await page.goto('/');
  await page.getByRole('button', { name: CHIP }).click();
  const panel = page.getByRole('dialog', { name: CHIP });
  await expect(panel.getByRole('radio', { name: 'Claude Code' })).toBeFocused();
  await expect(panel.getByText('Loading')).toHaveCount(1);
  await expect(panel).toHaveAccessibleDescription('Loading…');
  parts.release();
  await expect(panel.getByRole('combobox')).toBeFocused();
  await expect(panel).toHaveAccessibleDescription('');
  await expect(panel.getByRole('option', { name: /model-b/ })).toBeVisible();
  await expect(panel.getByText('Loading')).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('button', { name: CHIP })).toBeFocused();
});

for (const [name, viewport] of [
  ['a laptop', LAPTOP],
  ['a phone', PHONE],
] as const) {
  test(`a panel whose models come late ends as one that opened whole, on ${name}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const parts = await holdParts(page, ['RunSettingsChoices']);
    const panel = page.getByRole('dialog', { name: CHIP });
    const places = async () => [await panel.boundingBox(), await messageBox(page).boundingBox()];
    await (await arrive(page)).click();
    await expect(panel.getByText('Loading')).toBeVisible();
    parts.release();
    await expect(panel.getByRole('combobox')).toBeFocused();
    await expect(panel).toBeInViewport({ ratio: 1 });
    await page.waitForTimeout(400);
    const late = await places();

    await page.keyboard.press('Escape');
    await expect(panel).toHaveCount(0);
    await page.waitForTimeout(400);
    await page.getByRole('button', { name: CHIP }).click();
    await expect(panel.getByRole('combobox')).toBeFocused();
    await page.waitForTimeout(400);
    expect(late).toEqual(await places());
  });
}

test('a reader who chose an agent meanwhile keeps focus there', async ({ page }) => {
  await page.setViewportSize(LAPTOP);
  const parts = await holdParts(page, ['RunSettingsChoices']);
  await page.goto('/');
  await page.getByRole('button', { name: CHIP }).click();
  const panel = page.getByRole('dialog', { name: CHIP });
  await expect(panel.getByRole('radio', { name: 'Claude Code' })).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(panel.getByRole('radio', { name: 'Codex' })).toBeFocused();
  parts.release();
  await expect(panel.locator('[data-run-setting="model"] [role="listbox"]')).toBeVisible();
  await expect(panel.getByRole('radio', { name: 'Codex' })).toBeFocused();
});

test('models that could not be downloaded can be asked for again from the panel', async ({
  page,
}) => {
  await page.setViewportSize(LAPTOP);
  const parts = await holdParts(page, ['RunSettingsChoices']);
  parts.refuse(true);
  await page.goto('/');
  // The page's own download: one that came later would bring the models with no Retry pressed.
  await parts.refusal;
  await page.getByRole('button', { name: CHIP }).click();
  const panel = page.getByRole('dialog', { name: CHIP });
  await expect(panel.getByRole('alert')).toContainText('could not be loaded');
  parts.refuse(false);
  parts.release();
  await panel.getByRole('button', { name: 'Retry' }).click();
  await expect(panel.getByRole('combobox')).toBeFocused();
  await expect(panel.getByRole('radiogroup', { name: 'Reasoning' })).toBeVisible();
});
