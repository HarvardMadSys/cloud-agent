import { type Page } from '@playwright/test';

type File = { size: number; binary: boolean } & Record<string, unknown>;

/** The Files pane of a task whose workspace holds `files`, by name. */
export async function openFiles(page: Page, files: Record<string, File>) {
  await page.route('**/api/v1/agent/jobs/source/files**', (route) => {
    const path = new URL(route.request().url()).searchParams.get('path') ?? '';
    const root = {
      source: 'workspace',
      path: '',
      kind: 'directory',
      entries: Object.entries(files).map(([name, { size }]) => ({
        name,
        path: name,
        kind: 'file',
        size,
      })),
    };
    const file = { source: 'workspace', path, kind: 'file', truncated: false, ...files[path] };
    return route.fulfill({ json: path ? file : root });
  });
  await page.goto('/source');
  await page.getByRole('button', { name: 'Open workspace' }).click();
  // A region beside the chat, and on a phone a dialog over it.
  const workspace = page.getByLabel('Task workspace', { exact: true });
  const views = workspace.getByRole('tablist', { name: 'Workspace views' });
  await views.getByRole('tab', { name: 'Files' }).click();
  return { workspace, views };
}
