import { type Locator, type Page } from '@playwright/test';
import { box, noUnknownCalls, openWorkspace, taskActions } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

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
 * Leaves out the header's hidden controls, which are inert of their own while they are not shown,
 * and the copy a closed overlay fades out as (`exitGhost`).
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

async function open(page: Page) {
  await page.goto('/source');
  const toggle = page.getByRole('button', { name: 'Open workspace' });
  await toggle.click();
  const sheet = page.getByRole('dialog', { name: 'Task workspace' });
  await expect(sheet).toBeVisible();
  // It slides in from the window's edge; its box is read once it is there.
  await settled(sheet);
  return { toggle, sheet };
}

test.afterEach(noUnknownCalls);

test.describe('at 884 px', () => {
  test.use({ viewport: { width: 884, height: 685 } });

  test('the workspace is a sheet at the window’s edge over the dimmed page, and gives it back', async ({
    page,
  }) => {
    const { toggle, sheet } = await open(page);

    expect(await box(sheet)).toEqual({ x: 884 - 560, y: 0, width: 560, height: 685 });
    await expect(sheet).toHaveAttribute('aria-modal', 'true');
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

    await expect(sheet.getByRole('tab', { name: /^Git/ })).toBeFocused();
    await expectFocusHeldBy(page, 12);

    await sheet.getByRole('tab', { name: /^Git/ }).focus();
    await page.keyboard.press('Escape');
    await expect(sheet).toBeHidden();
    await expect(toggle).toBeFocused();
    expect(await madeInert(page)).toBe(0);
  });

  test('a click on the dimmed page closes the sheet', async ({ page }) => {
    const { toggle, sheet } = await open(page);

    await page.mouse.click(100, 400);

    await expect(sheet).toBeHidden();
    await expect(toggle).toBeFocused();
  });

  test('the Context view stays the current one under the sheet', async ({ page }) => {
    await page.route('**/api/v1/agent/jobs/source/thread/context**', (route) =>
      route.fulfill({ status: 404, json: { detail: 'No context' } }),
    );
    await page.goto('/source');
    const views = page.getByRole('navigation', { name: 'Run views' });
    await views.getByRole('button', { name: 'context' }).click();
    await page.getByRole('button', { name: 'Open workspace' }).click();
    const sheet = page.getByRole('dialog', { name: 'Task workspace' });
    await expect(sheet).toBeVisible();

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

  test('a part of the workspace covers the page under the bar, whose back gives it back', async ({
    page,
  }) => {
    await page.goto('/source');
    await openWorkspace(page, 'Changes');
    const part = page.getByRole('region', { name: 'Task workspace' });
    await settled(part);

    const bar = await box(page.locator('header.app-bar'));
    const under = bar.y + bar.height;
    expect(await box(part)).toEqual({ x: 0, y: under, width: 404, height: 685 - under });
    await expect(page.getByRole('heading', { level: 1, name: 'Changes' })).toBeFocused();
    // The conversation stays under it, out of reach.
    const covered = page.locator('[inert]').filter({ has: page.locator('[data-conversation]') });
    await expect(covered).toHaveCount(1);

    await page.getByRole('button', { name: 'Back to chat' }).click();
    await expect(part).toBeHidden();
    await expect(taskActions(page)).toBeFocused();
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
      await openWorkspace(page, 'Changes');
      const sheet = page.locator('#job-workspace-pane');
      const git = sheet.getByLabel('Git workspace');

      await expect(git.getByRole('tab', { name: /^preview$/i })).toHaveAttribute(
        'aria-selected',
        'true',
      );
      const preview = git.getByRole('region', { name: 'Preview of NOTES.md' });
      await expect(preview.getByRole('heading', { name: 'Notes', level: 1 })).toBeVisible();
      await git.getByRole('button', { name: 'About Scratch' }).click();
      const about = page.getByRole('dialog', { name: 'About Scratch' });
      await expect(about).toContainText('are not saved to GitHub');
      await page.keyboard.press('Escape');
      await expect(about).toBeHidden();
      await expect(git.getByRole('button', { name: 'Download workspace' })).toBeVisible();
      await expect(git.getByText('main', { exact: true })).toHaveCount(0);
      await expect(git.getByRole('tab', { name: /^review$/i })).toHaveCount(0);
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
