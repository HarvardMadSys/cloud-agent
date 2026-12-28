import type { Page } from '@playwright/test';
import { ago, configure, noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

const none = { count: 0, paths: [] as string[] };
const CHANGES = {
  goes: { count: 2, paths: ['src/parser/new_tokens.py', 'tests/test_new_tokens.py'] },
  changes: {
    count: 1_204,
    paths: Array.from({ length: 40 }, (_, index) => `src/parser/generated/module_${index}.py`),
  },
  returns: { count: 1, paths: ['src/parser/tokens.py'] },
  left_alone: none,
};

/** The files' restores, which the page asks for and lists, as the service would keep them. */
async function serveRestores(page: Page) {
  const restores: Record<string, unknown>[] = [];
  await page.route(/\/v1\/agent\/jobs\/[^/]+\/files\/restore(s|\?.*)?$/, async (route) => {
    const request = route.request();
    if (request.url().endsWith('/restores')) return route.fulfill({ json: { restores } });
    if (request.method() === 'GET') return route.fulfill({ json: CHANGES });
    const body = request.postDataJSON() as { request_id: string; reverses?: string };
    const now = new Date().toISOString();
    const second = request.url().includes('/jobs/second/');
    restores.unshift({
      id: body.request_id,
      job_id: second ? 'second' : 'source',
      thread_id: 'source',
      turn_no: second ? 2 : 1,
      reverses: body.reverses ?? null,
      requested_at: now,
      finished_at: now,
      complete: true,
      reversible: true,
      changes: CHANGES,
    });
    return route.fulfill({ json: restores[0] });
  });
}

test.beforeEach(async ({ page, request }) => {
  await configure(request, {
    jobs: { source: { files_saved: true, created_at: ago(60), thread_id: 'source' } },
  });
  await serveRestores(page);
});
test.afterEach(noUnknownCalls);

test('files go back to before a run, and are put back', async ({ page }) => {
  await page.goto('/source');
  await page.getByRole('button', { name: 'Restore files', exact: true }).click();
  const asks = page.getByRole('dialog', { name: 'Restore files to before run 1?' });
  await expect(asks).toContainText('2 files will be deleted');
  await expect(asks).toContainText('1,204 files will go back to their earlier contents');
  await expect(asks.getByRole('button', { name: 'Cancel', exact: true })).toBeFocused();
  // Long lists scroll inside the dialog, so its answers stay in view.
  await expect(asks.getByRole('button', { name: 'Restore files', exact: true })).toBeInViewport();
  await asks.getByRole('button', { name: 'Restore files', exact: true }).click();
  await expect(asks).toHaveCount(0);

  await expect(page.getByText('Files restored to before run 1.')).toBeVisible();
  await page.getByRole('button', { name: 'Put back', exact: true }).click();
  const undoes = page.getByRole('dialog', { name: 'Put the files back?' });
  await undoes.getByRole('button', { name: 'Put back', exact: true }).click();
  await expect(page.getByText('The restore of the files was undone.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Put back', exact: true })).toHaveCount(0);

  await page.getByRole('button', { name: 'Restore again', exact: true }).click();
  const again = page.getByRole('dialog', { name: 'Restore the files again?' });
  await again.getByRole('button', { name: 'Restore again', exact: true }).click();
  await expect(page.getByText('Files restored to before run 1.')).toHaveCount(2);
  // The button that was pressed is gone; the new line's takes its focus.
  await expect(page.getByRole('button', { name: 'Put back', exact: true })).toBeFocused();
});

test('Edit & rewind restores the files first when asked, and the new task can put them back', async ({
  page,
  request,
}) => {
  await configure(request, {
    jobs: {
      second: {
        files_saved: true,
        created_at: ago(30),
        thread_id: 'source',
        turn_no: 2,
        parent_job_id: 'source',
        task_prompt: 'Rewrite the parser',
      },
    },
  });
  const calls: string[] = [];
  page.on('request', (sent) => {
    if (sent.method() === 'POST' && /\/(restore|fork)$/.test(sent.url()))
      calls.push(new URL(sent.url()).pathname.replace(/^.*\/jobs\//, ''));
  });
  await page.goto('/second');
  await page.getByRole('button', { name: 'Edit & rewind', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Edit and rewind?' });
  await expect(dialog.getByRole('button', { name: 'Fork and edit', exact: true })).toBeFocused();
  const choice = dialog.getByRole('checkbox', {
    name: 'Also restore the files to before run 2',
    exact: true,
  });
  await expect(choice).not.toBeChecked();
  await choice.check();
  await expect(dialog).toContainText('2 files will be deleted');
  const yes = dialog.getByRole('button', { name: 'Restore and edit', exact: true });
  await expect(yes).toBeInViewport();
  await yes.click();

  await expect(page).toHaveURL(/\/fork-1$/);
  expect(calls).toEqual(['second/files/restore', 'source/fork']);
  await expect(page.getByRole('textbox', { name: 'Add a follow-up' })).toHaveValue(
    'Rewrite the parser',
  );
  await expect(page.getByText('Files restored to before run 2 of another task.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Put back', exact: true })).toBeVisible();
});
