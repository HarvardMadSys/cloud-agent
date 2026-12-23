import { type Locator, type Page } from '@playwright/test';
import { box, noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

function added(path: string, lines: number) {
  return [
    `diff --git a/${path} b/${path}`,
    'new file mode 100644',
    'index 0000000..1111111',
    '--- /dev/null',
    `+++ b/${path}`,
    `@@ -0,0 +1,${lines} @@`,
    ...Array.from({ length: lines }, (_, line) => `+${path} line ${line + 1}`),
  ].join('\n');
}

const FILES: [string, number][] = [
  ['README.md', 4],
  ['src/app.py', 150],
  ['src/util.py', 40],
  ['tests/test_app.py', 60],
];

function nameBar(git: Locator, path: string) {
  return git.locator('.agent-git-file-name', {
    has: git.page().getByRole('heading', { name: path, exact: true }),
  });
}

/**
 * The fixture's conversation, changing `files`; without a repository when `scratch`. With `hold`,
 * each file's read waits until `answer` is called.
 */
async function openChanges(
  page: Page,
  files: [string, number][],
  { scratch = false, hold = false } = {},
) {
  const patch = files.map(([path, lines]) => added(path, lines)).join('\n');
  const changes = files.map(([path]) => ({ code: '??', path }));
  const read: string[] = [];
  const held: (() => Promise<void>)[] = [];
  let holding = hold;
  if (scratch) {
    await page.route(/\/api\/v1\/agent\/jobs\/source(\/thread)?(\?|$)/, async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      if (Array.isArray(body.jobs))
        body.jobs = body.jobs.map((job: object) => ({ ...job, repo: null }));
      await route.fulfill({ response, json: { ...body, repo: null } });
    });
    await page.route('**/api/v1/agent/jobs/source/files**', (route) => {
      const path = new URL(route.request().url()).searchParams.get('path') ?? '';
      if (path) read.push(path);
      const lines = files.find(([name]) => name === path)?.[1] ?? 0;
      const content = Array.from({ length: lines }, (_, line) => `${path} line ${line + 1}`).join(
        '\n',
      );
      const file = {
        source: 'workspace',
        path,
        kind: 'file',
        status: 'added',
        content,
        size: content.length,
        binary: false,
        truncated: false,
      };
      const root = { source: 'workspace', path: '', kind: 'directory', entries: [] };
      const respond = () => route.fulfill({ json: path ? file : root });
      if (holding && path) held.push(respond);
      else return respond();
      return undefined;
    });
  }
  await page.route('**/api/v1/agent/jobs/source/git/metadata*', (route) =>
    route.fulfill({
      json: {
        available: true,
        revision: 'b'.repeat(64),
        branch: 'main',
        changes,
        change_count: changes.length,
      },
    }),
  );
  await page.route('**/api/v1/agent/jobs/source/git', (route) =>
    route.fulfill({
      json: {
        available: true,
        revision: 'b'.repeat(64),
        branch: 'main',
        changes,
        change_count: changes.length,
        patch,
        commits: [],
      },
    }),
  );
  await page.goto('/source');
  await page.getByRole('button', { name: 'Open workspace' }).click();
  await page.getByRole('tab', { name: /^Git/ }).click();
  const git = page.getByLabel('Git workspace');
  const panel = page.locator('#workspace-panel-git');
  async function answer() {
    holding = false;
    await Promise.all(held.splice(0).map((respond) => respond()));
  }
  return { git, panel, read, answer };
}

test.afterEach(noUnknownCalls);

test.describe('beside the conversation on a laptop screen', () => {
  test.use({ viewport: { width: 1046, height: 685 } });

  test('stacks every file, holds the name of the one being read under the jump selector, and jumps to one', async ({
    page,
  }) => {
    const { git, panel } = await openChanges(page, FILES);

    await expect(git.getByRole('heading', { level: 3 })).toHaveText(FILES.map(([path]) => path));
    await expect(git.getByRole('region', { name: 'Diff for README.md' })).toBeVisible();
    await expect(git.getByRole('region', { name: 'Diff for src/app.py' })).toBeVisible();
    await expect(git.getByRole('navigation', { name: 'Changed files' })).toBeHidden();
    const jump = git.getByRole('combobox', { name: 'Jump to a file' });
    await expect(jump).toBeVisible();

    await nameBar(git, 'src/app.py').evaluate((bar) => {
      const scroller = bar.closest('#workspace-panel-git')!;
      const file = bar.closest('[data-changed-file]')!;
      scroller.scrollTop +=
        file.getBoundingClientRect().top - scroller.getBoundingClientRect().top + 1000;
    });
    const picker = await box(git.locator('.agent-git-file-picker'));
    expect(picker.y).toBeGreaterThanOrEqual((await box(panel)).y - 1);
    expect(
      Math.abs((await box(nameBar(git, 'src/app.py'))).y - (picker.y + picker.height)),
    ).toBeLessThan(2);

    await jump.click();
    await page.getByRole('option', { name: /^tests\/test_app\.py / }).click();

    await expect(git.getByRole('heading', { name: 'tests/test_app.py' })).toBeFocused();
    const name = await box(nameBar(git, 'tests/test_app.py'));
    expect(Math.abs(name.y - (picker.y + picker.height))).toBeLessThan(2);
    await expect(jump).toHaveText('Jump to a file');
  });

  test('in full screen, lists the files beside them and keeps the list in view', async ({
    page,
  }) => {
    const { git, panel } = await openChanges(page, FILES);
    await page.getByRole('button', { name: 'Full screen' }).click();

    const list = git.getByRole('navigation', { name: 'Changed files' });
    await expect(list).toBeVisible();
    await expect(git.getByRole('combobox', { name: 'Jump to a file' })).toBeHidden();

    await list.getByRole('button', { name: /^src\/util\.py/ }).click();

    await expect(git.getByRole('heading', { name: 'src/util.py' })).toBeFocused();
    const top = (await box(panel)).y;
    expect(Math.abs((await box(nameBar(git, 'src/util.py'))).y - top)).toBeLessThan(2);
    expect(Math.abs((await box(list)).y - top)).toBeLessThan(2);
  });
});

test.describe('a count that could not be read', () => {
  test.use({ viewport: { width: 1280, height: 685 } });

  test('is a dash that keeps its place, and becomes the panel’s once that has read the files', async ({
    page,
  }) => {
    const patch = FILES.map(([path, lines]) => added(path, lines)).join('\n');
    const changed = FILES.map(([path]) => ({ code: '??', path }));
    const status = { available: true, revision: 'b'.repeat(64), branch: 'main', changes: changed };
    await page.route('**/api/v1/agent/jobs/source/git/metadata*', (route) =>
      route.fulfill({
        status: 503,
        json: { error: { code: 'workspace_unavailable', message: 'The host is restarting.' } },
      }),
    );
    await page.route('**/api/v1/agent/jobs/source/git', (route) =>
      route.fulfill({ json: { ...status, change_count: FILES.length, patch, commits: [] } }),
    );
    await page.goto('/source');
    const changes = page.getByRole('button', { name: /^Changes/ });
    await expect(changes).toHaveAccessibleDescription('Changed files could not be counted');
    await expect(changes).toHaveText('Changes');
    const dash = await changes.locator('span').evaluate((count) => {
      const { width, borderTopWidth, borderTopStyle } = getComputedStyle(count, '::before');
      return { width, borderTopWidth, borderTopStyle };
    });
    expect(dash).toEqual({ width: '8px', borderTopWidth: '1px', borderTopStyle: 'solid' });
    const uncounted = await box(changes);

    await changes.click();

    await expect(page.getByLabel('Git workspace').getByRole('heading', { level: 3 })).toHaveCount(
      FILES.length,
    );
    await expect(changes).toHaveText(`Changes${FILES.length}`);
    await expect(changes).toHaveAccessibleDescription(`${FILES.length} changed files`);
    expect(await box(changes)).toEqual(uncounted);
  });
});

test.describe('a task without a repository on a phone', () => {
  test.use({ viewport: { width: 404, height: 685 } });

  test('reads a preview only as its file comes near the screen', async ({ page }) => {
    const many: [string, number][] = Array.from({ length: 12 }, (_, index) => [
      `notes/${String(index + 1).padStart(2, '0')}.txt`,
      40,
    ]);
    const { git, read } = await openChanges(page, many, { scratch: true });

    const first = git.getByRole('region', { name: 'Preview of notes/01.txt' });
    await expect(first).toContainText('notes/01.txt line 1');
    expect(read.length).toBeLessThan(many.length);
    expect(read).not.toContain('notes/12.txt');

    const jump = git.getByRole('combobox', { name: 'Jump to a file' });
    await jump.click();
    await page.getByRole('option', { name: /^notes\/12\.txt / }).click();

    await expect(git.getByRole('region', { name: 'Preview of notes/12.txt' })).toContainText(
      'notes/12.txt line 1',
    );
    expect(read).toContain('notes/12.txt');
    const shown = await box(git.getByRole('region', { name: 'Preview of notes/12.txt' }));
    expect(shown.x + shown.width).toBeLessThanOrEqual(404);
  });

  test('holds a file’s place while its preview is read, so the files after it wait', async ({
    page,
  }) => {
    const many: [string, number][] = Array.from({ length: 30 }, (_, index) => [
      `notes/${String(index + 1).padStart(2, '0')}.txt`,
      3,
    ]);
    const { git, read, answer } = await openChanges(page, many, { scratch: true, hold: true });

    const first = git.getByRole('region', { name: 'Preview of notes/01.txt' });
    await expect(first).toContainText('Loading file…');
    // Shrunk to its loading line, the box would bring the next files near the view, and each would
    // start a read of its own.
    expect((await box(first)).height).toBeGreaterThan(300);
    expect(read.length).toBeLessThanOrEqual(4);

    await answer();
    await expect(first).toContainText('notes/01.txt line 3');
    expect((await box(first)).height).toBeLessThan(200);
    await expect.poll(() => read.length).toBeGreaterThan(4);
  });
});
