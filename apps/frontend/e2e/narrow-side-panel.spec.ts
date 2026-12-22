import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { settled } from './motion';
import { expect, test } from './network-change';

// Only a browser lays the page out, so where the workspace goes on a narrow
// screen is measured here. Below 1024px it once took the conversation's place
// under a "Back to chat" bar, while the header's Chat, Trajectory and Context
// tabs still showed the covered view as the current one. Now it is a sheet
// over the page: the page stays laid out, dimmed and out of reach behind it,
// and focus and Escape belong to the sheet until it closes.

async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

async function box(locator: Locator) {
  const found = await locator.boundingBox();
  if (!found) throw new Error('Not laid out');
  return found;
}

/** The element drawn on top at the centre of `locator`, as a click there would reach. */
async function topAt(page: Page, locator: Locator) {
  const { x, y, width, height } = await box(locator);
  return page.evaluate(
    ([px, py]) => {
      const hit = document.elementFromPoint(px, py);
      if (hit?.closest('[data-sheet-scrim]')) return 'scrim';
      if (hit?.closest('#job-workspace-pane')) return 'sheet';
      return hit?.tagName ?? null;
    },
    [x + width / 2, y + height / 2],
  );
}

/**
 * How many elements the page made inert, leaving out the header's hidden
 * controls, which are inert of their own while they are not shown
 * (`HeaderSlot`), and the copy a closed overlay fades out as (`exitGhost`).
 */
function madeInert(page: Page) {
  return page.evaluate(
    () =>
      [...document.querySelectorAll('[inert]')].filter(
        (element) =>
          !element.parentElement?.matches('.agent-conversation-slot[data-shown="false"]') &&
          // The closed scrim's fading copy, which takes no input while it lasts.
          !element.hasAttribute('data-exit-ghost'),
      ).length,
  );
}

/** Tab through the page `count` times; every stop is in the sheet, or the browser's own UI. */
async function expectFocusHeldBy(page: Page, count: number) {
  for (let step = 0; step < count; step += 1) {
    await page.keyboard.press('Tab');
    const where = await page.evaluate(() => {
      const active = document.activeElement;
      if (!active || active === document.body) return 'outside the page';
      return active.closest('#job-workspace-pane') ? 'sheet' : active.outerHTML.slice(0, 80);
    });
    expect(['sheet', 'outside the page']).toContain(where);
  }
}

async function openWorkspace(page: Page) {
  await page.goto('/source');
  const toggle = page.getByRole('button', { name: 'Open workspace' });
  await toggle.click();
  const sheet = page.getByRole('dialog', { name: 'Task workspace' });
  await expect(sheet).toBeVisible();
  // It slides in from the window's edge; its box is read once it is there.
  await settled(sheet);
  return { toggle, sheet };
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

test.describe('at 884 px', () => {
  test.use({ viewport: { width: 884, height: 685 } });

  test('the workspace is a sheet at the window’s edge over the dimmed page, and gives it back', async ({
    page,
  }) => {
    const { toggle, sheet } = await openWorkspace(page);

    // The pane's default width, from the right edge, the window's full height.
    expect(await box(sheet)).toEqual({ x: 884 - 560, y: 0, width: 560, height: 685 });
    await expect(sheet).toHaveAttribute('aria-modal', 'true');
    // The conversation is still laid out under the sheet and the dimmed page,
    // and the header's views name it. A click on the views reaches neither.
    const conversation = page.getByRole('region', { name: 'Task progress' });
    expect((await box(conversation)).width).toBeGreaterThan(300);
    const views = page.getByRole('navigation', { name: 'Run views' });
    await expect(views.getByRole('button', { name: 'chat' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(['scrim', 'sheet']).toContain(await topAt(page, views));
    expect(await topAt(page, sheet.getByRole('tab', { name: /^Git/ }))).toBe('sheet');
    await expect(page.getByRole('button', { name: 'Back to chat' })).toHaveCount(0);

    // Focus is in the sheet, and Tab keeps it there.
    await expect(sheet.getByRole('tab', { name: /^Git/ })).toBeFocused();
    await expectFocusHeldBy(page, 12);

    await sheet.getByRole('tab', { name: /^Git/ }).focus();
    await page.keyboard.press('Escape');
    await expect(sheet).toBeHidden();
    await expect(toggle).toBeFocused();
    expect(await madeInert(page)).toBe(0);
  });

  test('a click on the dimmed page closes the sheet', async ({ page }) => {
    const { toggle, sheet } = await openWorkspace(page);

    await page.mouse.click(100, 400);

    await expect(sheet).toBeHidden();
    await expect(toggle).toBeFocused();
  });

  test('the Context view stays the current one under the sheet', async ({ page }) => {
    // What the view reads is not what this measures; it says it has nothing.
    await page.route('**/api/v1/agent/jobs/source/thread/context**', (route) =>
      route.fulfill({ status: 404, json: { detail: 'No context' } }),
    );
    await page.goto('/source');
    const views = page.getByRole('navigation', { name: 'Run views' });
    await views.getByRole('button', { name: 'context' }).click();
    await page.getByRole('button', { name: 'Open workspace' }).click();
    const sheet = page.getByRole('dialog', { name: 'Task workspace' });
    await expect(sheet).toBeVisible();

    // The view the tab names is still laid out, under the sheet.
    await expect(views.getByRole('button', { name: 'context' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect((await box(page.getByRole('region', { name: 'Task progress' }))).width).toBeGreaterThan(
      300,
    );
    await sheet.getByRole('button', { name: 'Close sidebar' }).click();
    await expect(sheet).toBeHidden();
    await expect(views.getByRole('button', { name: 'context' })).toHaveAttribute(
      'aria-current',
      'page',
    );
  });
});

test.describe('at 404 px', () => {
  test.use({ viewport: { width: 404, height: 685 } });

  test('the workspace covers the window, and its close button gives the page back', async ({
    page,
  }) => {
    const { toggle, sheet } = await openWorkspace(page);

    expect(await box(sheet)).toEqual({ x: 0, y: 0, width: 404, height: 685 });
    await expectFocusHeldBy(page, 8);

    await sheet.getByRole('button', { name: 'Close sidebar' }).click();
    await expect(sheet).toBeHidden();
    await expect(toggle).toBeFocused();
    await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  });
});

test.describe('at 1280 px', () => {
  test.use({ viewport: { width: 1280, height: 800 } });

  test('the workspace stays a column beside the conversation', async ({ page }) => {
    await page.goto('/source');
    await page.getByRole('button', { name: 'Open workspace' }).click();

    const workspace = page.getByRole('region', { name: 'Task workspace' });
    const conversation = page.getByRole('region', { name: 'Task progress' });
    await expect(workspace).toBeVisible();
    await settled(workspace);
    const pane = await box(workspace);
    expect(pane.width).toBe(560);
    expect(pane.x + pane.width).toBe(1280);
    expect(pane.y).toBeGreaterThan(0);
    const beside = await box(conversation);
    expect(beside.x + beside.width).toBeLessThanOrEqual(pane.x);
    expect(await page.locator('[data-sheet-scrim]').count()).toBe(0);
    expect(await madeInert(page)).toBe(0);
  });
});

// A conversation without a repository: nothing in it is on GitHub, so its
// Changes lead with the files themselves, and the diff is one view away.
const NOTES = '# Notes\n\nKept in the workspace.\n';
const PATCH = [
  'diff --git a/NOTES.md b/NOTES.md',
  'new file mode 100644',
  'index 0000000..3b18e51',
  '--- /dev/null',
  '+++ b/NOTES.md',
  '@@ -0,0 +1,3 @@',
  '+# Notes',
  '+',
  '+Kept in the workspace.',
].join('\n');

/** The fixture's conversation, as one without a repository whose workspace holds NOTES.md. */
async function scratchTask(page: Page) {
  await page.route(/\/api\/v1\/agent\/jobs\/source(\/thread)?(\?|$)/, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    if (Array.isArray(body.jobs))
      body.jobs = body.jobs.map((job: object) => ({ ...job, repo: null }));
    await route.fulfill({ response, json: { ...body, repo: null } });
  });
  await page.route('**/api/v1/agent/jobs/source/git', (route) =>
    route.fulfill({
      json: {
        available: true,
        revision: 'b'.repeat(64),
        branch: 'main',
        changes: [],
        change_count: 1,
        patch: PATCH,
        commits: [],
      },
    }),
  );
  await page.route('**/api/v1/agent/jobs/source/files**', (route) => {
    const path = new URL(route.request().url()).searchParams.get('path') ?? '';
    const root = {
      source: 'workspace',
      path: '',
      kind: 'directory',
      entries: [{ name: 'NOTES.md', path: 'NOTES.md', kind: 'file', size: NOTES.length }],
    };
    const file = {
      source: 'workspace',
      path,
      kind: 'file',
      status: 'added',
      content: NOTES,
      size: NOTES.length,
      binary: false,
      truncated: false,
    };
    return route.fulfill({ json: path ? file : root });
  });
}

for (const width of [884, 404]) {
  test.describe(`a task without a repository, at ${width} px`, () => {
    test.use({ viewport: { width, height: 685 } });

    test('its Changes lead with a preview of the file, say it is not on GitHub, and keep the diff', async ({
      page,
    }) => {
      await scratchTask(page);
      await page.goto('/source');
      await page.getByRole('button', { name: 'Open workspace' }).click();
      const sheet = page.getByRole('dialog', { name: 'Task workspace' });
      await sheet.getByRole('tab', { name: /^Git/ }).click();
      const git = sheet.getByLabel('Git workspace');

      await expect(git.getByRole('tab', { name: /^preview$/i })).toHaveAttribute(
        'aria-selected',
        'true',
      );
      const preview = git.getByRole('region', { name: 'Preview of NOTES.md' });
      await expect(preview.getByRole('heading', { name: 'Notes', level: 1 })).toBeVisible();
      await expect(git.getByText('are not saved to GitHub', { exact: false })).toBeVisible();
      await expect(git.getByRole('button', { name: 'Download workspace' })).toBeVisible();
      await expect(git.getByText('main', { exact: true })).toHaveCount(0);
      await expect(git.getByRole('tab', { name: /^review$/i })).toHaveCount(0);
      // The preview fits the sheet, which fits the window.
      const shown = await box(preview);
      expect(shown.x).toBeGreaterThanOrEqual(0);
      expect(shown.x + shown.width).toBeLessThanOrEqual(width);

      await git.getByRole('tab', { name: /^diff$/i }).click();
      await expect(git.getByRole('region', { name: 'Diff for NOTES.md' })).toContainText(
        '+Kept in the workspace.',
      );
    });
  });
}
