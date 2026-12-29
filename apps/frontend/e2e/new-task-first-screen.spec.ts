import { type Page } from '@playwright/test';
import { messageBox, state } from './fixture';
import { expect, test } from './network-change';

// Everything that can stand above or around the box is on: a first visit, no GitHub connection, and
// new models on offer.

const FIRST_SCREEN = { width: 1084, height: 685 };
const PHONE = { width: 414, height: 685 };

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.route('**/api/v1/agent/config', async (route) => {
    const config = await (await route.fetch()).json();
    await route.fulfill({
      json: {
        ...config,
        repos: [],
        github_connected: false,
        github_install_url: '/settings/integrations',
        kept_models: true,
      },
    });
  });
  await page.route('**/api/v1/agent/model-connections/kept-models', (route) =>
    route.fulfill({
      json: {
        offers: [
          {
            connection_id: `mconn_${'0'.repeat(32)}`,
            connection_name: 'Fixture provider',
            models: ['kept-a', 'kept-b', 'kept-c'],
            room: 13,
          },
        ],
      },
    }),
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

async function arrive(page: Page) {
  await page.goto('/');
  const box = page.getByRole('textbox', { name: 'What shall we build?' });
  await expect(box).toBeVisible();
  await expect(box).toHaveAttribute('placeholder', 'Describe a task');
  await expect(
    page.getByRole('button', { name: 'Agent, model and reasoning' }),
  ).toHaveAccessibleDescription(/ 3 new models available$/);
  return box;
}

test('the task box starts in the top two fifths of a laptop window, Run above the fold', async ({
  page,
}) => {
  await page.setViewportSize(FIRST_SCREEN);
  const box = await arrive(page);

  const top = (await box.boundingBox())!.y;
  expect(top).toBeLessThanOrEqual(FIRST_SCREEN.height * 0.4);
  await expect(box).toBeInViewport({ ratio: 1 });
  for (const control of [
    page.getByRole('button', { name: /^Project:/ }),
    page.getByRole('button', { name: 'Agent, model and reasoning' }),
    page.getByRole('button', { name: /^Run/ }),
  ]) {
    await expect(control).toBeInViewport({ ratio: 1 });
  }
  const composer = (await messageBox(page).boundingBox())!;
  expect(composer.y + composer.height).toBeLessThanOrEqual(FIRST_SCREEN.height);
  const dot = page
    .getByRole('button', { name: 'Agent, model and reasoning' })
    .locator('[data-new-models]');
  await expect(dot).toBeVisible();
  await expect(page.getByRole('button', { name: /new models? available/ })).toHaveCount(0);
  await expect(page.getByText('Enter to run · Shift + Enter for a new line')).toBeHidden();
  await expect(box).toHaveAccessibleDescription(/Enter to run/);
  await expect(box).toBeFocused();
});

// Chromium focuses a link it clicks, and the sidebar stays mounted through the navigation, so the
// link still has focus when the page is ready.
test('the caret is in the box after the sidebar’s New task link', async ({ page }) => {
  await page.route('**/api/v1/agent/sessions?*', (route) =>
    route.fulfill({ json: { sessions: [], total: 0, next_cursor: null, projects: [] } }),
  );
  await page.setViewportSize(FIRST_SCREEN);
  await page.goto('/archived');
  const link = page.getByRole('link', { name: 'New task', exact: true });
  await expect(link).toBeVisible();
  await page.evaluate(() => {
    (window as Window & { stayed?: boolean }).stayed = true;
  });
  await link.click();
  const box = page.getByRole('textbox', { name: 'What shall we build?' });
  await expect(box).toBeVisible();
  expect(await page.evaluate(() => (window as Window & { stayed?: boolean }).stayed === true)).toBe(
    true,
  );
  await expect(box).toBeFocused();
});

test.describe('on a phone', () => {
  test.use({ viewport: PHONE, isMobile: true, hasTouch: true });

  test('the whole task box is on the first screen, and no keyboard opens over it', async ({
    page,
  }) => {
    const box = await arrive(page);
    await expect(box).toBeInViewport({ ratio: 1 });
    await expect(box).not.toBeFocused();
  });

  test('the run settings chip shares its row with Run, and no Enter hint shows', async ({
    page,
  }) => {
    const box = await arrive(page);
    const chip = page.getByRole('button', { name: 'Agent, model and reasoning' });
    const run = page.getByRole('button', { name: /^Run/ });
    await expect(chip).toBeInViewport({ ratio: 1 });
    await expect(run).toBeInViewport({ ratio: 1 });
    const [chipBox, runBox] = [(await chip.boundingBox())!, (await run.boundingBox())!];
    expect(Math.abs(chipBox.y + chipBox.height / 2 - (runBox.y + runBox.height / 2))).toBeLessThan(
      4,
    );
    expect(chipBox.x + chipBox.width).toBeLessThanOrEqual(runBox.x);
    await expect(page.getByText('Enter to run · Shift + Enter for a new line')).toBeHidden();
    await expect(box).not.toHaveAccessibleDescription(/Enter to run/);

    await chip.tap();
    const panel = page.getByRole('dialog', { name: 'Agent, model and reasoning' });
    await expect(panel).toBeInViewport({ ratio: 1 });
    await expect(panel.getByRole('radiogroup', { name: 'Agent', exact: true })).toBeVisible();
    await expect(panel.getByRole('listbox', { name: 'Model', exact: true })).toBeVisible();
  });
});
