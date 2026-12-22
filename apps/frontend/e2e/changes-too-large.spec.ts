import { type Page } from '@playwright/test';
import { box, noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

const COUNT = 2464;
const TOO_LARGE = 'These changes are too large to preview here.';

/** A workspace whose status read counts the changes and leaves their list out. */
async function openTooLarge(page: Page) {
  const reads: string[] = [];
  const changes = Array.from({ length: COUNT }, (_, index) => ({
    code: '??',
    path: `logs/run-${String(index).padStart(4, '0')}.log`,
  }));
  await page.route('**/api/v1/agent/jobs/source/git/metadata*', (route) => {
    const counted = new URL(route.request().url()).searchParams.has('changes_limit');
    reads.push(counted ? 'count' : 'list');
    return route.fulfill({
      json: {
        available: true,
        revision: 'c'.repeat(64),
        branch: 'main',
        changes: counted ? [] : changes,
        change_count: COUNT,
        ...(counted ? { changes_omitted: true, too_large: true } : {}),
      },
    });
  });
  await page.route('**/api/v1/agent/jobs/source/git', (route) => {
    reads.push('full');
    return route.fulfill({
      status: 413,
      json: {
        detail: {
          error: {
            type: 'workspace_unavailable',
            message: 'workspace command output is too large',
          },
        },
      },
    });
  });
  await page.route('**/api/v1/agent/jobs/source/files**', (route) =>
    route.fulfill({ json: { source: 'workspace', path: '', kind: 'directory', entries: [] } }),
  );
  await page.goto('/source');
  return reads;
}

test.afterEach(noUnknownCalls);

test.describe('changes too large to read, on a laptop screen', () => {
  test.use({ viewport: { width: 1084, height: 685 } });

  test('rounds the count, says why the diff is not shown, and hands focus to Files', async ({
    page,
  }) => {
    const reads = await openTooLarge(page);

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
    await expect(git.getByText(TOO_LARGE)).toBeVisible();
    await expect(
      git.getByText('Open Files and choose Changes to see which files changed.'),
    ).toBeVisible();
    await expect(git.getByText('No changes yet.')).toHaveCount(0);
    await expect(git.getByText(/command output/)).toHaveCount(0);
    await expect(git.getByText('Unavailable')).toHaveCount(0);
    // The status read said so, and neither the full view nor the list was asked for.
    expect(new Set(reads)).toEqual(new Set(['count']));

    await git.getByRole('button', { name: 'Open Files' }).click();
    const files = page.getByRole('tab', { name: /^Files$/ });
    await expect(files).toBeFocused();
    await expect(files).toHaveAttribute('aria-selected', 'true');
    await page.getByRole('tab', { name: /^Changes\s*2,464$/ }).click();
    await expect(page.getByRole('button', { name: 'logs/run-0000.log' })).toBeVisible();
    await expect(page.locator('[data-workspace-file]')).toHaveCount(COUNT);
    expect(reads.filter((read) => read === 'list')).toHaveLength(1);
    expect(reads).not.toContain('full');
  });

  test('reads the changes themselves on Refresh', async ({ page }) => {
    const reads = await openTooLarge(page);
    await page.getByRole('button', { name: /^Changes\s*2\.4K\+$/ }).click();
    const git = page.getByLabel('Git workspace');
    await expect(git.getByText(TOO_LARGE)).toBeVisible();

    await git.getByRole('button', { name: 'Refresh' }).click();

    await expect.poll(() => reads.filter((read) => read === 'full').length).toBe(1);
    await expect(git.getByText(TOO_LARGE)).toBeVisible();
  });
});

test.describe('the count before its first answer', () => {
  test.use({ viewport: { width: 1084, height: 685 } });

  test('leaves the badge empty, and keeps its width and place when the count is zero', async ({
    page,
  }) => {
    let answer = () => {};
    const asked = new Promise<void>((resolve) => {
      answer = resolve;
    });
    await page.route('**/api/v1/agent/jobs/source/git/metadata*', async (route) => {
      await asked;
      await route.fulfill({
        json: {
          available: true,
          revision: 'c'.repeat(64),
          branch: 'main',
          changes: [],
          change_count: 0,
          changes_omitted: false,
          too_large: false,
        },
      });
    });
    await page.goto('/source');

    const changes = page.getByRole('button', { name: /^Changes/ });
    await expect(changes).toHaveText('Changes');
    await expect(changes).toHaveAccessibleName('Changes');
    await expect(changes).toHaveAccessibleDescription('Counting changed files…');
    const badge = changes.locator('span');
    const before = [await box(changes), await box(badge)];

    answer();

    await expect(changes).toHaveText('Changes0');
    await expect(changes).toHaveAccessibleDescription('0 changed files');
    expect([await box(changes), await box(badge)]).toEqual(before);
  });
});
