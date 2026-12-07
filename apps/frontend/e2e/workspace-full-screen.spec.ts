import { type APIRequestContext, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Only a browser lays the workspace out, so whether full screen covers the
// window, and stays put while a document moves within itself, is measured
// here. GFM's footnotes come under a heading only a screen reader sees, which
// is positioned absolutely; placed against the full-screen pane rather than
// the document, it made the pane overflow, and a link to the end of the
// document scrolled the whole pane up, its tab bar out of the window.

const DOCUMENT = [
  '# Notes',
  '',
  'Jump to [the end](#the-end).',
  '',
  ...Array.from({ length: 60 }, (_, line) => `Line ${line + 1} of the notes.\n`),
  '## The end',
  '',
  'A claim.[^why]',
  '',
  '[^why]: The reason for it.',
].join('\n');

async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

/** The workspace beside the conversation, reading NOTES.md as a document. */
async function openDocument(page: Page) {
  await page.route('**/api/v1/agent/jobs/source/files**', (route) => {
    const path = new URL(route.request().url()).searchParams.get('path') ?? '';
    const root = {
      source: 'workspace',
      path: '',
      kind: 'directory',
      entries: [{ name: 'NOTES.md', path: 'NOTES.md', kind: 'file', size: DOCUMENT.length }],
    };
    const file = {
      source: 'workspace',
      path,
      kind: 'file',
      content: DOCUMENT,
      size: DOCUMENT.length,
      binary: false,
      truncated: false,
    };
    return route.fulfill({ json: path ? file : root });
  });
  await page.goto('/source');
  await page.getByRole('button', { name: 'Open workspace' }).click();
  const workspace = page.getByRole('region', { name: 'Job workspace' });
  const views = workspace.getByRole('tablist', { name: 'Workspace views' });
  await views.getByRole('tab', { name: 'Files' }).click();
  await workspace.getByRole('button', { name: 'NOTES.md' }).click();
  await expect(workspace.getByRole('heading', { name: 'Notes', level: 1 })).toBeVisible();
  return { workspace, views };
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

test.use({ viewport: { width: 1280, height: 800 } });

test('full screen covers the window and keeps its tab bar while a document moves within itself', async ({
  page,
}) => {
  const { workspace, views } = await openDocument(page);
  await workspace.getByRole('button', { name: 'Full screen' }).click();

  await expect(workspace).toHaveAttribute('data-full-screen', 'true');
  expect(await workspace.boundingBox()).toEqual({ x: 0, y: 0, width: 1280, height: 800 });
  const bar = await views.boundingBox();
  expect(bar?.y).toBe(0);

  // The document has too little below its last heading to bring it to the top.
  await workspace.getByRole('link', { name: 'the end' }).click();

  await expect(workspace.getByRole('heading', { name: 'The end', level: 2 })).toBeInViewport();
  // The document scrolled; the pane around it did not.
  expect(await workspace.evaluate((pane) => pane.scrollTop)).toBe(0);
  expect(await views.boundingBox()).toEqual(bar);
  await expect(workspace.getByRole('button', { name: 'Exit full screen' })).toBeInViewport();

  // Escape, outside a text box or the terminal, gives the page back.
  await views.getByRole('tab', { name: 'Files' }).focus();
  await page.keyboard.press('Escape');

  await expect(workspace).not.toHaveAttribute('data-full-screen');
  await expect(workspace.getByRole('button', { name: 'Full screen' })).toBeVisible();
  expect((await workspace.boundingBox())!.width).toBeLessThan(1280);
});
