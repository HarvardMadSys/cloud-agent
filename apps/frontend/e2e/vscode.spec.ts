import type { Page } from '@playwright/test';
import { configure, noUnknownCalls, state } from './fixture';
import { expect, test } from './network-change';
import { openFiles } from './workspaceFiles';

// VS Code on a task's workspace: the real workbench and its workers, under the page's own
// Content-Security-Policy, over a workspace the test holds.

test.afterEach(noUnknownCalls);

test.setTimeout(90_000);

async function offer(page: Page) {
  await page.route('**/api/v1/agent/config', async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), vscode_enabled: true } });
  });
}

/** Serves `files`, by path, and keeps what is saved to them. */
async function serve(page: Page, files: Map<string, string>) {
  await page.route(/\/api\/v1\/agent\/jobs\/source\/files(\?|$)/, async (route) => {
    const request = route.request();
    const path = new URL(request.url()).searchParams.get('path') ?? '';
    if (request.method() === 'PUT') files.set(path, request.postDataJSON().content);
    const content = files.get(path);
    const common = { source: 'workspace', path, truncated: false, binary: false, writable: true };
    if (content !== undefined) {
      return route.fulfill({ json: { ...common, kind: 'file', content, size: content.length } });
    }
    const below = [...files.keys()].filter((name) => !path || name.startsWith(`${path}/`));
    if (!below.length) return route.fulfill({ status: 404, json: { detail: 'Not found' } });
    const names = new Map(
      below.map((name) => {
        const [first, ...rest] = name.slice(path ? path.length + 1 : 0).split('/');
        return [first, rest.length ? 'directory' : 'file'];
      }),
    );
    const entries = [...names].map(([name, kind]) => ({
      name,
      kind,
      path: path ? `${path}/${name}` : name,
    }));
    return route.fulfill({ json: { ...common, kind: 'directory', entries } });
  });
}

test('is offered in the Files pane only where the deployment turned it on', async ({ page }) => {
  const files = { 'a.py': { content: 'a = 1', size: 5, binary: false } };
  let { workspace } = await openFiles(page, files);
  await expect(workspace.getByRole('button', { name: 'a.py' })).toBeVisible();
  await expect(workspace.getByRole('link', { name: 'Open in VS Code' })).toHaveCount(0);

  await offer(page);
  ({ workspace } = await openFiles(page, files));
  await expect(workspace.getByRole('link', { name: 'Open in VS Code' })).toHaveAttribute(
    'href',
    '/vscode/source',
  );
});

test('says that it is off to a reader who has the address', async ({ page }) => {
  await page.goto('/vscode/source');
  await expect(page.getByRole('heading', { name: 'VS Code is turned off' })).toBeVisible();
});

test('opens the workspace, saves to it, and asks before saving over the agent', async ({
  page,
}, info) => {
  const refusals: string[] = [];
  page.on('console', (message) => {
    if (/Content.Security.Policy|Refused to/i.test(message.text())) refusals.push(message.text());
  });
  // The repository's settings apply, but not those for saving.
  const settings = {
    'editor.lineNumbers': 'off',
    'files.autoSave': 'afterDelay',
    'files.autoSaveDelay': 1,
    'files.saveConflictResolution': 'overwriteFileOnDisk',
  };
  const files = new Map([
    ['.vscode/settings.json', JSON.stringify(settings)],
    ['README.md', '# Demo\n'],
    ['src/main.py', 'def main():\n    return 1\n'],
  ]);
  await offer(page);
  await serve(page, files);
  await page.goto('/vscode/source');

  const explorer = page.getByRole('tree', { name: 'Files Explorer' });
  await explorer.getByRole('treeitem', { name: 'src' }).click();
  await explorer.getByRole('treeitem', { name: 'main.py' }).dblclick();
  const code = page.locator('.monaco-editor .view-lines').first();
  await expect(code).toContainText('def main():');
  // The highlighter's WebAssembly ran: `def` has a colour of its own.
  await expect(code.locator('span', { hasText: /^def$/ })).toBeVisible();
  await page.screenshot({ path: info.outputPath('vscode.png') });

  await code.click();
  await page.keyboard.press('Control+End');
  await page.keyboard.type('# mine');
  await expect(page.locator('.monaco-editor .line-numbers')).toHaveCount(0);
  await expect(page.locator('.tab.dirty')).toBeVisible();
  expect(files.get('src/main.py')).toBe('def main():\n    return 1\n');
  await page.keyboard.press('Control+s');
  await expect.poll(() => files.get('src/main.py')).toBe('def main():\n    return 1\n# mine');

  // The agent changes the open file, without changing its length, while the reader types.
  await page.keyboard.type('!');
  files.set('src/main.py', 'def main():\n    return 2\n# mine');
  await page.keyboard.press('Control+s');
  const refused = page.getByRole('dialog').getByText(/content of the file is newer/);
  await expect(refused).toBeVisible();
  expect(files.get('src/main.py')).toBe('def main():\n    return 2\n# mine');
  await page.screenshot({ path: info.outputPath('conflict.png') });

  expect(refusals).toEqual([]);
});

test('opens the chat’s terminal and ends it with the page', async ({ page, request }, info) => {
  await offer(page);
  // By the service and not a route: a route holds what a closing page sends.
  const entries = [{ name: 'README.md', path: 'README.md', kind: 'file', size: 7 }];
  await configure(request, {
    files: { '': { source: 'workspace', path: '', kind: 'directory', entries } },
  });
  await page.goto('/vscode/source');
  await expect(page.getByRole('treeitem', { name: 'README.md' })).toBeVisible();

  // VS Code drops the key until it has set its terminals up.
  const terminals = async () => (await state(request)).terminals;
  await expect(async () => {
    await page.keyboard.press('Control+Shift+Backquote');
    await expect.poll(terminals, { timeout: 2000 }).not.toEqual([]);
  }).toPass();
  const typed = page.waitForRequest('**/jobs/source/terminals/*/input');
  await page.locator('.terminal.xterm').click();
  await page.keyboard.type('l');
  expect((await typed).postDataJSON()).toEqual({ data: btoa('l') });
  await page.screenshot({ path: info.outputPath('terminal.png') });

  await page.unrouteAll();
  await page.goto('about:blank');
  await expect.poll(terminals).toEqual([]);
});
