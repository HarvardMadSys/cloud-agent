// TEMPORARY, for this pull request's review only: removed before merge.
import type { Page } from '@playwright/test';
import { test } from './network-change';

const FILES: Record<string, string> = {
  'a.js': 'const   a = {b:1}\nfoo( a )\n',
  'b.js': 'const   b = {b:1}\nfoo( b )\n',
  'a.yaml': 'a: 1\na: 2\n',
  'a.toml': 'a = 1\na = 2\nb   =    [1,2]\n',
};
const DEFAULTS = [
  'esbenp.prettier-vscode',
  'redhat.vscode-yaml',
  'tamasfe.even-better-toml',
  'vscodevim.vim',
  'dracula-theme.theme-dracula',
  'PKief.material-icon-theme',
];

async function open(page: Page, files: Map<string, string>) {
  await page.route('**/api/v1/agent/config', async (route) => {
    const response = await route.fetch();
    const offered = { vscode_enabled: true, vscode_extensions: DEFAULTS };
    await route.fulfill({ response, json: { ...(await response.json()), ...offered } });
  });
  await page.route(/\/api\/v1\/agent\/jobs\/source\/files(\?|$)/, async (route) => {
    const request = route.request();
    const path = new URL(request.url()).searchParams.get('path') ?? '';
    if (request.method() === 'PUT') files.set(path, request.postDataJSON().content);
    const common = { source: 'workspace', path, truncated: false, binary: false, writable: true };
    const content = files.get(path);
    if (content !== undefined)
      return route.fulfill({ json: { ...common, kind: 'file', content, size: content.length } });
    if (path) return route.fulfill({ status: 404, json: { detail: 'Not found' } });
    const entries = [...files.keys()].map((name) => ({ name, path: name, kind: 'file' }));
    return route.fulfill({ json: { ...common, kind: 'directory', entries } });
  });
  await page.goto('/vscode/source');
}

for (const kind of ['included']) {
  test(`real ${kind}`, async ({ page }) => {
    test.setTimeout(240_000);
    page.setDefaultTimeout(20_000);
    const files = new Map(Object.entries(FILES));
    const said: string[] = [];
    page.on('console', (m) => {
      if (['error', 'warning'].includes(m.type())) said.push(m.text().slice(0, 300));
    });
    const found: Record<string, unknown> = {};
    const print = (part: string) => {
      const text = JSON.stringify(found).replace(/%/g, '%25').slice(0, 6000);
      // eslint-disable-next-line no-console
      console.log(`\n::notice title=${kind} ${part}::${text}`);
      for (const key of Object.keys(found)) delete found[key];
    };
    const flat = async (selector: string, size = 300) =>
      (await page.locator(selector).allInnerTexts()).map((t) =>
        t.replace(/\s+/g, ' ').slice(0, size),
      );
    const code = page.locator('.monaco-editor .view-lines').first();
    const edit = async (name: string) => {
      const row = page.getByRole('treeitem', { name });
      if (!(await row.isVisible())) await page.getByRole('tab', { name: /^Explorer/ }).click();
      await page.getByRole('treeitem', { name }).dblclick();
      await page.getByRole('tab', { name }).first().waitFor();
      await code.click();
    };
    const look = async (part: string) => {
      found.code = await code.innerText();
      found.squiggles = await page.locator('.monaco-editor .cdr[class*="squiggly"]').count();
      found.status = await flat('.statusbar');
      found.notices = await flat('.notification-list-item');
      found.dialogs = await flat('.monaco-dialog-box');
      print(part);
    };
    const step = async (part: string, run: () => Promise<void>) => {
      try {
        await run();
      } catch (cause) {
        found.error = String(cause).slice(0, 600);
        print(`${part} failed`);
      }
    };
    const began = Date.now();
    await open(page, files);
    await page.getByRole('treeitem', { name: 'a.js' }).waitFor();
    found.shown = Date.now() - began;
    if (kind === 'included') {
      await step('prettier', async () => {
        await edit('a.js');
        await page.locator('.statusbar', { hasText: 'Prettier' }).waitFor();
        found.ready = Date.now() - began;
        for (let i = 0; i < 8; i += 1) {
          await page.keyboard.press('Shift+Alt+F');
          await page.waitForTimeout(1500);
          if ((await code.innerText()).includes('{ b: 1 }')) break;
        }
        found.formatted = Date.now() - began;
        await look('prettier');
      });
      for (const name of ['a.toml']) {
        await step(name, async () => {
          await edit(name);
          await page.waitForTimeout(9000);
          await look(name);
          await code.click();
          await page.keyboard.press('Shift+Alt+F');
          await page.waitForTimeout(3000);
          await look(`${name} formatted`);
        });
      }
      await step('view', async () => {
        await page.getByRole('tab', { name: /^Extensions/ }).click();
        await page.waitForTimeout(6000);
        found.view = await flat('.sidebar .pane', 900);
        await look('view');
      });
      await step('reload', async () => {
        await page.reload();
        await edit('b.js');
        await page.locator('.statusbar', { hasText: 'Prettier' }).waitFor();
        for (let i = 0; i < 15; i += 1) {
          await page.keyboard.press('Shift+Alt+F');
          await page.waitForTimeout(1000);
          if ((await code.innerText()).includes('{ b: 1 }')) break;
        }
        await look('reload');
      });
    } else {
      await page.getByRole('tab', { name: /^Extensions/ }).click();
      await page.waitForTimeout(6000);
      found.view = await flat('.sidebar .pane', 900);
      print('view');
      for (const name of DEFAULTS.filter((id) => !/prettier|toml/.test(id))) {
        await step(name, async () => {
          await page.locator('.extensions-search-container .monaco-editor').click();
          await page.keyboard.press('Control+A');
          await page.keyboard.type(`@id:${name}`);
          await page.waitForTimeout(3000);
          const row = page.locator('.extensions-list .monaco-list-row').first();
          await row.getByRole('button', { name: 'Install', exact: true }).click();
          await page.getByRole('button', { name: /Trust Publisher/ }).click();
          await row.getByRole('button', { name: /^Install/ }).waitFor({ state: 'detached' });
          await page.waitForTimeout(3000);
          found.background = await page
            .locator('.monaco-workbench')
            .first()
            .evaluate((e) => getComputedStyle(e).backgroundColor);
          found.view = await flat('.sidebar .pane', 500);
          print(name);
        });
      }
      await step('yaml', async () => {
        await edit('a.yaml');
        await page.waitForTimeout(8000);
        await look('yaml');
      });
      await step('vim', async () => {
        await edit('a.js');
        await page.waitForTimeout(3000);
        await page.keyboard.press('Escape');
        await page.keyboard.type('ggdd', { delay: 150 });
        await page.waitForTimeout(1000);
        found.icon = await page
          .getByRole('treeitem', { name: 'a.js' })
          .locator('.monaco-icon-label')
          .first()
          .evaluate((e) => getComputedStyle(e, '::before').backgroundImage.slice(0, 120));
        await look('vim');
      });
    }
    found.said = [...new Set(said)].slice(0, 14);
    print('console');
  });
}
