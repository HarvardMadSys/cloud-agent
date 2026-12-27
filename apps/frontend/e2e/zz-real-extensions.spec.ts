// TEMPORARY, for this pull request's review only: removed before merge.
import type { Page } from '@playwright/test';
import { expect, test } from './network-change';

test.setTimeout(150_000);

const FILES: Record<string, string> = {
  'a.js': 'const   a = {b:1}\nfoo( a )\n',
  'a.yaml': 'a: 1\na: 2\n',
  'a.py': 'import os\nx=1\n',
  'a.md': '# Title\n\nteh wrod\n',
};

async function open(page: Page, files: Map<string, string>) {
  await page.route('**/api/v1/agent/config', async (route) => {
    const response = await route.fetch();
    const offered = { vscode_enabled: true, vscode_extensions: ['*'] };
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

const TRIES: [string, string][] = [
  ['vscodevim.vim', 'a.js'],
  ['esbenp.prettier-vscode', 'a.js'],
  ['redhat.vscode-yaml', 'a.yaml'],
  ['dracula-theme.theme-dracula', 'a.js'],
  ['PKief.material-icon-theme', 'a.js'],
  ['eamodio.gitlens', 'a.js'],
  ['usernamehw.errorlens', 'a.js'],
];

for (const [id, name] of TRIES) {
  test(`real ${id}`, async ({ page }) => {
    page.setDefaultTimeout(20_000);
    const files = new Map(Object.entries(FILES));
    const said: string[] = [];
    page.on('console', (m) => {
      if (['error', 'warning'].includes(m.type())) said.push(m.text().slice(0, 260));
    });
    page.on('requestfailed', (r) => said.push(`failed ${r.url().slice(0, 150)}`));
    const found: Record<string, unknown> = { id };
    try {
      await open(page, files);
      await page.getByRole('tab', { name: /^Extensions/ }).click({ timeout: 40_000 });
      await page.locator('.extensions-search-container .monaco-editor').click();
      await page.keyboard.type(`@id:${id}`);
      await page.waitForTimeout(4000);
      const row = page.locator('.extensions-list .monaco-list-row').first();
      await row.waitFor({ timeout: 20_000 });
      found.row = (await row.innerText()).replace(/\s+/g, ' ').slice(0, 200);
      found.label = (await row.getAttribute('aria-label'))?.slice(0, 200);
      const install = row.getByRole('button', { name: 'Install', exact: true });
      found.installable = await install.isEnabled();
      if (found.installable) {
        await install.click();
        const trust = page.getByRole('button', { name: /Trust Publisher/ });
        await trust.click({ timeout: 10_000 }).catch(() => (found.trust = 'not asked'));
        const anyway = page.getByRole('button', { name: /Install Anyway/ });
        await anyway.click({ timeout: 8_000 }).then(
          () => (found.limited = 'asked'),
          () => (found.limited = 'not asked'),
        );
        await expect(row.getByRole('button', { name: /^Install/ }))
          .toHaveCount(0, { timeout: 25_000 })
          .catch(() => (found.installed = false));
        await page.waitForTimeout(3000);
        found.after = (await row.innerText().catch(() => '')).replace(/\s+/g, ' ').slice(0, 200);
        await page.getByRole('tab', { name: /^Explorer/ }).click();
        await page.getByRole('treeitem', { name }).dblclick();
        const code = page.locator('.monaco-editor .view-lines').first();
        await code.waitFor();
        await page.waitForTimeout(5000);
        await code.click();
        if (id === 'vscodevim.vim') {
          await page.keyboard.press('Escape');
          await page.keyboard.type('ggdd', { delay: 150 });
        }
        if (id === 'esbenp.prettier-vscode') {
          await page.keyboard.press('Control+Shift+I');
          await page.waitForTimeout(6000);
        }
        await page.waitForTimeout(1500);
        found.code = (await code.innerText()).slice(0, 120);
        found.squiggles = await page.locator('.monaco-editor .cdr[class*="squiggly"]').count();
        found.status = (await page.locator('.statusbar').innerText())
          .replace(/\s+/g, ' ')
          .slice(0, 160);
        found.background = await page
          .locator('.monaco-workbench')
          .first()
          .evaluate((e) => getComputedStyle(e).backgroundColor);
        found.icon = await page
          .getByRole('treeitem', { name })
          .locator('.monaco-icon-label')
          .first()
          .evaluate((e) => getComputedStyle(e, '::before').backgroundImage.slice(0, 120));
      }
      await page.getByRole('tab', { name: /^Extensions/ }).click();
      await row.click();
      await page.waitForTimeout(3000);
      found.page = (
        await page
          .locator('.extension-editor')
          .first()
          .innerText()
          .catch(() => '')
      )
        .replace(/\s+/g, ' ')
        .slice(0, 420);
      found.notices = (await page.locator('.notification-list-item').allInnerTexts()).map((t) =>
        t.replace(/\s+/g, ' ').slice(0, 250),
      );
    } catch (cause) {
      found.error = String(cause).slice(0, 400);
      found.body = (
        await page
          .locator('body')
          .innerText()
          .catch(() => '')
      ).slice(0, 700);
    }
    found.said = [...new Set(said)].slice(0, 8);
    delete found.label;
    const message = JSON.stringify(found).replace(/%/g, '%25');
    // eslint-disable-next-line no-console
    console.log(`\n::notice title=real ${id}::${message}`);
  });
}
