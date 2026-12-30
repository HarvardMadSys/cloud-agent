import type { Page } from '@playwright/test';
import { ago, configure, noUnknownCalls, outlineGone } from './fixture';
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
  await page.route(/\/v1\/agent\/jobs\/source\/files\/restore(s|\?.*)?$/, async (route) => {
    const request = route.request();
    if (request.url().endsWith('/restores')) return route.fulfill({ json: { restores } });
    if (request.method() === 'GET') return route.fulfill({ json: CHANGES });
    const body = request.postDataJSON() as { request_id: string; reverses?: string };
    const now = new Date().toISOString();
    restores.unshift({
      id: body.request_id,
      job_id: 'source',
      thread_id: 'source',
      turn_no: 1,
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

test.describe('on a touch screen', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('a tap says why a run’s files cannot be restored', async ({ page, request }) => {
    await configure(request, {
      jobs: { source: { files_saved: false, files_not_saved: 'too_large' } },
    });
    await page.goto('/source');
    const restore = page.getByRole('button', { name: 'Restore files', exact: true });
    await expect(restore).toHaveAttribute('aria-disabled', 'true');
    const reason = page
      .getByRole('tooltip')
      .filter({ hasText: 'The files before this run were not saved: they are too large.' });
    await expect(reason).toBeHidden();
    await outlineGone(page);
    // Playwright takes an aria-disabled button for one that cannot be tapped.
    await restore.tap({ force: true });
    await expect(reason).toBeVisible();
    await expect(page.getByRole('dialog')).toHaveCount(0);
  });
});
