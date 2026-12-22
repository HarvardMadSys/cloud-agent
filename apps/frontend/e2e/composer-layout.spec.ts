import { type Page } from '@playwright/test';
import { expect, test } from './network-change';
import { agentConfig, offers } from './modelConnectionFixtures';

// The new-task composer's one row of controls under the task box, in the same
// surface: what the task carries, where it runs, how, and Run. Long names must
// wrap to a second row or truncate by the composer's own width rather than
// scroll sideways or slide under Run, which once left the model clipped and
// reasoning out of sight. The agent, model and reasoning level share one chip
// whose panel holds their pickers.

const connection = `mconn_${'e'.repeat(32)}`;
const repo = 'an-organization-with-a-long-name/a-repository-name-long-enough-to-truncate';
const branch = 'feature/a-branch-name-long-enough-to-need-truncation';
const model = 'provider-model-with-a-very-long-identifier-2026-11-04';

test.beforeEach(async ({ page, request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await page.route('**/api/v1/agent/config', (route) =>
    route.fulfill({
      json: agentConfig({
        repos: [repo, 'fixture/repository'],
        runtimes: ['claude-code', 'codex'],
        default_model: model,
        default_model_connection_id: connection,
        model_connections_enabled: true,
        model_connections: [
          {
            id: connection,
            name: 'Fixture provider',
            models: [model],
            ...offers({ [model]: ['claude-code', 'codex'] }),
          },
        ],
        github_connected: true,
        github_install_url: null,
      }),
    }),
  );
  await page.route('**/api/v1/agent/branches*', (route) =>
    route.fulfill({ json: { branches: [branch, 'dev'], default: branch } }),
  );
});

test.afterEach(async ({ request }) => {
  const state = await (await request.get('/__fixture/state')).json();
  expect(state.unknown).toEqual([]);
  expect(state.creates).toEqual([]);
});

/** Every visible composer control, as boxes, with the composer's own box. */
async function controls(page: Page) {
  return page.locator('.ui-composer').evaluate((composer) => {
    const toolbar = composer.lastElementChild as HTMLElement;
    const boxes = [...toolbar.querySelectorAll<HTMLButtonElement>('button')]
      .filter((button) => button.getClientRects().length > 0)
      .map((button) => {
        const rect = button.getBoundingClientRect();
        return {
          name: button.getAttribute('aria-label') ?? button.textContent?.trim() ?? '',
          left: rect.left,
          right: rect.right,
          top: rect.top,
          bottom: rect.bottom,
        };
      });
    const rect = composer.getBoundingClientRect();
    const overflowing = [toolbar, ...toolbar.querySelectorAll<HTMLElement>('*')].filter(
      (element) => element.scrollWidth > element.clientWidth + 1 && !element.matches('span'),
    ).length;
    return { composer: { left: rect.left, right: rect.right }, boxes, overflowing };
  });
}

async function expectLaidOut(page: Page) {
  const { composer, boxes, overflowing } = await controls(page);
  expect(overflowing).toBe(0);
  for (const box of boxes) {
    expect(box.left, box.name).toBeGreaterThanOrEqual(composer.left);
    expect(box.right, box.name).toBeLessThanOrEqual(composer.right);
  }
  for (const [index, a] of boxes.entries()) {
    for (const b of boxes.slice(index + 1)) {
      const overlap =
        Math.min(a.right, b.right) - Math.max(a.left, b.left) > 0.5 &&
        Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 0.5;
      expect(overlap, `${a.name} overlaps ${b.name}`).toBe(false);
    }
  }
  const find = (pattern: RegExp) => boxes.find((box) => pattern.test(box.name))!;
  // In reading order, wrapped or not: what it carries, where, how, then Run.
  const order = [
    find(/^Add to message$/),
    find(/^Prompt options$/),
    find(/^Project:/),
    find(/^Branch$/),
    find(/^Agent, model and reasoning$/),
    find(/^Run/),
  ];
  for (const [index, next] of order.slice(1).entries()) {
    const before = order[index];
    const after = next.left >= before.right - 0.5 || next.top >= before.bottom - 0.5;
    expect(after, `${next.name} follows ${before.name}`).toBe(true);
  }
}

test('with short names every control shares one 36px row inside the surface', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.route('**/api/v1/agent/branches*', (route) =>
    route.fulfill({ json: { branches: ['dev'], default: 'dev' } }),
  );
  await page.goto(`/?repo=${encodeURIComponent('fixture/repository')}`);
  await expect(page.getByRole('button', { name: 'Branch', exact: true })).toHaveAttribute(
    'value',
    'dev',
  );
  const names = [
    'Add to message',
    'Prompt options',
    'Project: fixture/repository',
    'Branch',
    chipName,
  ];
  const run = (await page.getByRole('button', { name: /^Run/ }).boundingBox())!;
  expect(run.height).toBe(36);
  const surface = (await page.locator('.ui-composer').boundingBox())!;
  // 8px of padding and the 1px border, right and below.
  expect(surface.x + surface.width - (run.x + run.width)).toBeCloseTo(9, 0);
  expect(surface.y + surface.height - (run.y + run.height)).toBeCloseTo(9, 0);
  for (const name of names) {
    const control = (await page.getByRole('button', { name, exact: true }).boundingBox())!;
    expect(control.height, name).toBe(36);
    expect(control.y, name).toBe(run.y);
    expect(control.x + control.width, name).toBeLessThanOrEqual(run.x);
  }
});

const chipName = 'Agent, model and reasoning';

for (const width of [1280, 768, 390, 320]) {
  test(`composer controls wrap without overflow at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto(`/?repo=${encodeURIComponent(repo)}`);
    const repository = page.getByRole('button', { name: `Project: ${repo}`, exact: true });
    // The name is shown; the owner stays in the accessible name and title.
    await expect(repository).toHaveText('a-repository-name-long-enough-to-truncate');
    await expect(repository).toHaveAttribute('title', repo);
    await expect(page.getByRole('button', { name: 'Branch', exact: true })).toHaveAttribute(
      'value',
      branch,
    );
    const chip = page.getByRole('button', { name: chipName });
    await expect(chip).toHaveAccessibleDescription(new RegExp(`^Claude Code · ${model}`));
    await expectLaidOut(page);
    await expect(page.getByRole('button', { name: /^Run/ })).toBeInViewport({ ratio: 1 });

    await chip.click();
    const settings = page.getByRole('dialog', { name: chipName });
    await expect(settings).toBeInViewport({ ratio: 1 });
    await expect(settings.getByRole('radio', { name: 'Claude Code', exact: true })).toBeChecked();
    const models = settings.getByRole('listbox', { name: 'Model', exact: true });
    await expect(models).toBeFocused();
    await expect(models.getByRole('option', { selected: true })).toHaveText(model);
    await page.keyboard.press('Escape');
    await expect(settings).toHaveCount(0);
    await expect(chip).toBeFocused();
  });
}

// The pane centres the column with more room under it than over it, and only
// while the column fits: a pane too short for it starts at the heading.
test('the column sits a little above the middle of a tall pane, and at the top of a short one', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto(`/?repo=${encodeURIComponent('fixture/repository')}`);
  const heading = page.getByRole('heading', { level: 1, name: 'What should the agent do?' });
  await expect(heading).toBeVisible();
  const placed = () =>
    page.locator('#agents-workspace').evaluate((pane) => {
      const column = pane.querySelector('section')!.getBoundingClientRect();
      const surface = pane.querySelector('.ui-composer')!.getBoundingClientRect();
      const box = pane.getBoundingClientRect();
      return {
        above: column.top - box.top,
        below: box.bottom - column.bottom,
        pane: box.height,
        // What does not start on a whole pixel, down and across. Text and the
        // controls sized by it are as wide as their letters, so only the
        // column's own blocks are held to the grid across.
        grid: [
          ...[...pane.querySelectorAll('section, h1, p, textarea, button, li, .ui-composer')]
            .map((element) => element.getBoundingClientRect())
            .filter((rect) => rect.height > 0)
            .flatMap((rect) => [rect.top, rect.height]),
          column.left,
          column.width,
          surface.left,
        ].filter((value) => Math.abs(value - Math.round(value)) > 0.01),
        width: surface.width,
        scrolls: pane.scrollHeight > pane.clientHeight,
        scrolled: pane.scrollTop,
      };
    });
  const tall = await placed();
  expect(tall.scrolls).toBe(false);
  expect(tall.width).toBe(720);
  expect(tall.above).toBeGreaterThan(48);
  // 14% of the pane under it against 48px over it, and the rest shared
  // equally, to the pixel: the column sits on the screen's grid.
  const kept = Math.round(0.14 * tall.pane) - 48;
  expect(tall.below - tall.above - kept).toBeGreaterThanOrEqual(0);
  expect(tall.below - tall.above - kept).toBeLessThanOrEqual(1);
  expect(tall.grid).toEqual([]);

  await page.setViewportSize({ width: 1440, height: 420 });
  await expect.poll(async () => (await placed()).above).toBe(24);
  const short = await placed();
  expect(short.scrolls).toBe(true);
  expect(short.scrolled).toBe(0);
  expect(short.above).toBe(24);
  await expect(heading).toBeInViewport({ ratio: 1 });
});

// The box fades in as the page opens, without moving. A panel opened while it
// does is placed against the window, and is under the box on its chip's side
// once the box is drawn.
test('a panel opened while the box fades in stays under the box, by its chip', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.goto(`/?repo=${encodeURIComponent('fixture/repository')}`);
  const chip = page.getByRole('button', { name: chipName });
  await chip.click();
  const settings = page.getByRole('dialog', { name: chipName });
  await expect(settings).toBeVisible();
  await page
    .locator('.ui-composer')
    .evaluate((box) => Promise.all(box.getAnimations().map((animation) => animation.finished)));
  await expect(settings).toBeInViewport({ ratio: 1 });
  const [chipBox, panelBox, composer] = [
    (await chip.boundingBox())!,
    (await settings.boundingBox())!,
    (await page.locator('.ui-composer').boundingBox())!,
  ];
  // Lined up with the chip, or moved left to end at the box's right edge.
  const right = composer.x + composer.width;
  expect(Math.abs(panelBox.x - Math.min(chipBox.x, right - panelBox.width))).toBeLessThan(1);
  // Under the box, 8px away.
  expect(Math.abs(panelBox.y - (composer.y + composer.height) - 8)).toBeLessThan(1);
});

test('a composer narrower than the viewport wraps by its own width', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto(`/?repo=${encodeURIComponent(repo)}`);
  await expect(page.getByRole('button', { name: 'Branch', exact: true })).toHaveAttribute(
    'value',
    branch,
  );
  // No viewport breakpoint applies at this width; only the box itself is narrow.
  await page.locator('.ui-composer').evaluate((composer) => {
    (composer as HTMLElement).style.width = '280px';
  });
  await expectLaidOut(page);

  // The chip opens its panel from the keyboard, the arrow keys and Space
  // change the agent in place, and Escape hands focus back.
  const chip = page.getByRole('button', { name: chipName });
  await chip.focus();
  await page.keyboard.press('ArrowDown');
  const settings = page.getByRole('dialog', { name: chipName });
  await expect(settings.getByRole('listbox', { name: 'Model', exact: true })).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(settings.getByRole('radio', { name: 'Claude Code', exact: true })).toBeFocused();
  await page.keyboard.press('ArrowDown');
  const codex = settings.getByRole('radio', { name: 'Codex', exact: true });
  await expect(codex).toBeFocused();
  await page.keyboard.press('Space');
  await expect(codex).toBeChecked();
  await expect(chip).toHaveAccessibleDescription(/^Codex · /);
  await page.keyboard.press('Escape');
  await expect(settings).toHaveCount(0);
  await expect(chip).toBeFocused();
  await expectLaidOut(page);
});

test('the temporary workspace row has no branch', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  // A temporary workspace reads the account's global environment, not a repository's.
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
  await page.goto(`/?repo=${encodeURIComponent(':temporary')}`);
  await expect(page.getByRole('button', { name: 'Project: Scratch', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Branch', exact: true })).toHaveCount(0);
  const { composer, boxes, overflowing } = await controls(page);
  expect(overflowing).toBe(0);
  for (const box of boxes) expect(box.right, box.name).toBeLessThanOrEqual(composer.right);
});
