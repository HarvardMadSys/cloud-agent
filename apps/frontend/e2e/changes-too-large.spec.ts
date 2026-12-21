import { type APIRequestContext, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// A workspace whose Git lists thousands of files. The header counts them from
// the cheap status read, but the diff of them all is larger than the host
// returns, and it answers 413. The panel once showed the host's lowercase
// words in red above "No changes yet."; it now says what happened and where
// the files can be seen, and the Files tab it offers takes focus.

const COUNT = 2464;

async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

async function openTooLarge(page: Page) {
  const changes = Array.from({ length: COUNT }, (_, index) => ({
    code: '??',
    path: `logs/run-${String(index).padStart(4, '0')}.log`,
  }));
  await page.route('**/api/v1/agent/jobs/source/git/metadata', (route) =>
    route.fulfill({
      json: {
        available: true,
        revision: 'c'.repeat(64),
        branch: 'main',
        changes,
        change_count: COUNT,
      },
    }),
  );
  await page.route('**/api/v1/agent/jobs/source/git', (route) =>
    route.fulfill({
      status: 413,
      json: {
        detail: {
          error: {
            type: 'workspace_unavailable',
            message: 'workspace command output is too large',
          },
        },
      },
    }),
  );
  await page.route('**/api/v1/agent/jobs/source/files**', (route) =>
    route.fulfill({ json: { source: 'workspace', path: '', kind: 'directory', entries: [] } }),
  );
  await page.goto('/source');
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

test.describe('changes too large to read, on a laptop screen', () => {
  test.use({ viewport: { width: 1084, height: 685 } });

  test('rounds the count, says why the diff is not shown, and hands focus to Files', async ({
    page,
  }) => {
    await openTooLarge(page);

    const changes = page.getByRole('button', { name: /^Changes\s*2\.4K\+$/ });
    await expect(changes).toHaveAccessibleDescription('2,464 changed files');
    await changes.hover();
    await expect(page.getByRole('tooltip')).toHaveText('2,464 changed files');

    await changes.click();
    await expect(page.getByRole('tab', { name: /^Git\s*2\.4K\+$/ })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    const git = page.getByLabel('Git workspace');
    await expect(git.getByText('These changes are too large to preview here.')).toBeVisible();
    await expect(
      git.getByText('Open Files and choose Changes to see which files changed.'),
    ).toBeVisible();
    await expect(git.getByText('No changes yet.')).toHaveCount(0);
    await expect(git.getByText(/command output/)).toHaveCount(0);
    await expect(git.getByText('Unavailable')).toHaveCount(0);

    await git.getByRole('button', { name: 'Open Files' }).click();
    const files = page.getByRole('tab', { name: /^Files$/ });
    await expect(files).toBeFocused();
    await expect(files).toHaveAttribute('aria-selected', 'true');
    await page.getByRole('tab', { name: /^Changes\s*2464$/ }).click();
    await expect(page.getByRole('button', { name: 'logs/run-0000.log' })).toBeVisible();
  });
});
