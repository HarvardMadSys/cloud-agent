import { type Page } from '@playwright/test';
import { expectSlides } from './motion';
import { expect, test } from './network-change';
import { routeSettings } from './settingsFixtures';

// A row that is deleted, added or moved in a list outside the task sidebar and Chat
// (`components/ui/MovingRows.tsx`): what the change displaces sets off from where it was drawn.

const main = (page: Page) => page.locator('#agents-workspace');
interface Memory {
  id: string;
  content: string;
}

/** The memories of one account, which the page's own requests change. */
async function routeMemories(
  page: Page,
  start: Record<'memories' | 'pending' | 'archived', string[]>,
) {
  const named = (names: string[]): Memory[] => names.map((content) => ({ id: content, content }));
  const scope = {
    memories: named(start.memories),
    pending: named(start.pending),
    archived: named(start.archived),
  };
  const take = (id: string) => {
    for (const key of ['memories', 'pending', 'archived'] as const) {
      const found = scope[key].find((memory) => memory.id === id);
      scope[key] = scope[key].filter((memory) => memory !== found);
      if (found) return found;
    }
    throw new Error(`No memory ${id}`);
  };
  await page.route('**/api/v1/agent/memories**', async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.split('/memories')[1];
    if (path === '/projects') return route.fulfill({ json: { projects: [] } });
    const [, id, action] = path.split('/').map(decodeURIComponent);
    if (request.method() === 'POST' && action) {
      const found = take(id);
      scope.memories.unshift(found);
    } else if (request.method() === 'POST')
      scope.memories.push(...named([request.postDataJSON().content]));
    else if (request.method() === 'DELETE') take(id);
    const full = (memory: Memory) => ({
      ...memory,
      repo: null,
      origin: 'manual',
      version: 1,
      last_used_at: null,
    });
    return route.fulfill({
      json: {
        repo: null,
        enabled: true,
        native_import: false,
        memories: scope.memories.map(full),
        pending: scope.pending.map(full),
        archived: scope.archived.map(full),
        archived_next_cursor: null,
      },
    });
  });
}

const row = (page: Page, text: string) =>
  main(page).getByRole('listitem').filter({ hasText: text });

test.beforeEach(async ({ page }) => {
  // High enough that nothing a test follows is out of view.
  await page.setViewportSize({ width: 1280, height: 1100 });
  await routeSettings(page);
});

test('a deleted row fades out where it was, and what is under it closes up', async ({ page }) => {
  await routeMemories(page, {
    memories: ['First', 'Second', 'Third'],
    pending: [],
    archived: ['Old'],
  });
  await page.goto('/settings/memory');
  const archived = main(page).getByRole('button', { name: /^Archived/ });
  await expect(archived).toBeVisible();
  await row(page, 'First').getByRole('button', { name: 'Delete' }).click();
  const confirm = page.getByRole('alertdialog').getByRole('button', { name: 'Yes, delete' });
  await expect(confirm).toBeVisible();
  await expectSlides(
    page,
    [row(page, 'Second'), row(page, 'Third'), archived],
    async () => {
      await confirm.click();
      await expect(row(page, 'First')).toHaveCount(0);
    },
    async () => {
      await expect(page.locator('[data-exit-ghost]').getByText('First')).toBeVisible();
      // Focus goes to the row that takes its place, and not to the copy.
      await expect(row(page, 'Second').locator(':focus')).toHaveCount(1);
      // The group does not cut off the rows still under its edge.
      await expect(row(page, 'Third').locator('xpath=..')).toHaveCSS('overflow-y', 'visible');
    },
  );
});

test('a row that goes to another list moves both', async ({ page }) => {
  await routeMemories(page, {
    memories: ['First', 'Second'],
    pending: ['Offer', 'Other'],
    archived: ['Old'],
  });
  await page.goto('/settings/memory');
  const waiting = main(page).getByRole('list').filter({ hasText: 'Offer' });
  const heading = main(page).getByRole('heading', { name: /^Saved memories/ });
  await expect(waiting).toBeVisible();
  await expectSlides(page, [heading, row(page, 'Other')], async () => {
    await row(page, 'Offer').getByRole('button', { name: 'Approve' }).click();
    await expect(row(page, 'Offer').getByRole('button', { name: 'Delete' })).toBeVisible();
  });
});

test('the last row takes its section with it', async ({ page }) => {
  await routeMemories(page, {
    memories: ['First', 'Second'],
    pending: ['Offer'],
    archived: ['Old'],
  });
  await page.goto('/settings/memory');
  const heading = main(page).getByRole('heading', { name: /^Saved memories/ });
  await expect(heading).toBeVisible();
  await expectSlides(page, [heading], async () => {
    await row(page, 'Offer').getByRole('button', { name: 'Approve' }).click();
    await expect(row(page, 'Offer').getByRole('button', { name: 'Delete' })).toBeVisible();
  });
});

test('an added row fades in, and what is under the list makes room', async ({ page }) => {
  await routeMemories(page, { memories: [], pending: [], archived: ['Old'] });
  await page.goto('/settings/memory');
  const archived = main(page).getByRole('button', { name: /^Archived/ });
  await expect(archived).toBeVisible();
  const add = async (text: string) => {
    await main(page).getByRole('textbox').fill(text);
    await main(page).getByRole('button', { name: 'Add', exact: true }).click();
    await expect(row(page, text)).toBeVisible();
  };
  await add('First');
  await expectSlides(
    page,
    [archived],
    () => add('Second'),
    async () => {
      expect(
        Number(await row(page, 'Second').evaluate((element) => getComputedStyle(element).opacity)),
      ).toBeLessThan(0.5);
    },
  );
});

test('actions that change places slide past each other, and a removed one closes up', async ({
  page,
}) => {
  await page.goto('/settings/environments');
  await page.getByRole('button', { name: 'New environment', exact: true }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('tab', { name: 'Actions' }).click();
  const action = (name: string) =>
    dialog.getByRole('listitem').filter({ has: page.locator(`input[value="${name}"]`) });
  for (const name of ['build', 'lint', 'check']) {
    await dialog.getByRole('button', { name: 'Add action' }).click();
    await dialog.getByRole('textbox', { name: 'Action name' }).last().fill(name);
  }
  await expectSlides(page, [action('build'), action('lint')], () =>
    action('build').getByRole('button', { name: 'Move down' }).click(),
  );
  await expectSlides(page, [action('build'), action('check')], async () => {
    await action('lint').getByRole('button', { name: 'Remove action' }).click();
    await expect(action('lint')).toHaveCount(0);
  });
});
