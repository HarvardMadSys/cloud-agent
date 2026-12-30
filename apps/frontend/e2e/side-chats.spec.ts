import type { Page } from '@playwright/test';
import { messageBox, noUnknownCalls, openTaskSheet, openWorkspace } from './fixture';
import { expect, test } from './network-change';

test.afterEach(noUnknownCalls);

const SIDE = {
  thread_id: 'side-one',
  job_id: 'side-one-job',
  state: 'running',
  first_message: 'Why is the export so slow when it has more than a thousand rows in it?',
  sandbox_id: 'box',
  fork_anchor_job_id: 'source',
  last_activity_at: '2026-12-29T10:00:00Z',
};

async function serveSideChats(page: Page) {
  let chats = [SIDE, { ...SIDE, thread_id: 'side-two', job_id: 'two', state: 'succeeded' }];
  await page.route('**/api/v1/agent/threads/*/side-chats', (route) =>
    route.fulfill({ json: { side_chats: chats } }),
  );
  await page.route('**/api/v1/agent/jobs/side-one-job/cancel', (route) => {
    chats = chats.map((chat) => ({ ...chat, state: 'cancelled' }));
    return route.fulfill({ json: { job_id: 'side-one-job', cancel_requested: true } });
  });
  await page.route('**/api/v1/agent/sessions/delete', (route) => {
    const { thread_ids } = route.request().postDataJSON() as { thread_ids: string[] };
    chats = chats.filter((chat) => !thread_ids.includes(chat.thread_id));
    return route.fulfill({ json: { thread_ids } });
  });
}

test('a task’s side chats are listed, stopped and deleted in the workspace', async ({ page }) => {
  await serveSideChats(page);
  await page.goto('/source');
  await openWorkspace(page, 'Changes');

  await page.getByRole('button', { name: 'Side chats, 1 running' }).click();
  const menu = page.getByRole('menu', { name: 'Side chats' });
  await menu.getByRole('menuitem', { name: /^Stop/ }).click();
  await expect(page.getByRole('button', { name: 'Side chats', exact: true })).toBeVisible();
  await expect(menu).toBeFocused();

  await menu
    .getByRole('menuitem', { name: /^Delete/ })
    .first()
    .click();
  await page.getByRole('button', { name: 'Delete', exact: true }).click();
  await page.getByRole('button', { name: 'Side chats', exact: true }).click();
  await expect(menu.getByRole('menuitem', { name: /^Delete/ })).toHaveCount(1);
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 393, height: 720 }, isMobile: true, hasTouch: true });

  test('the task’s sheet lists, stops, deletes and starts them', async ({ page }) => {
    await serveSideChats(page);
    await page.goto('/source');
    let sheet = await openTaskSheet(page);
    await sheet.getByRole('button', { name: /^Side chats/ }).tap();
    sheet = page.getByRole('dialog', { name: 'Side chats' });
    await expect(sheet.getByRole('button', { name: 'Back' })).toBeFocused();
    await sheet.getByRole('button', { name: /^Stop/ }).tap();
    await expect(sheet.getByRole('button', { name: /, running$/ })).toHaveCount(0);
    await sheet
      .getByRole('button', { name: /^Delete/ })
      .first()
      .tap();
    await page.getByRole('button', { name: 'Delete', exact: true }).tap();
    await expect(sheet.getByRole('button', { name: /^Delete/ })).toHaveCount(1);

    await sheet.getByRole('button', { name: 'New side chat' }).tap();
    await expect(sheet).toHaveCount(0);
    const name = page.getByRole('heading', { level: 1, name: 'Side chat' });
    await expect(name).toBeFocused();
    // The side chat's own message box, not the one of the task under it.
    await expect(page.locator('#job-workspace-pane').getByRole('textbox')).toBeVisible();
    await expect(messageBox(page)).toHaveCount(1);

    // One that nothing was sent in is only here, and closing it goes back to the chat.
    sheet = await openTaskSheet(page);
    await sheet.getByRole('button', { name: /^Side chats/ }).tap();
    await page.getByRole('button', { name: 'Close Side chat' }).tap();
    await expect(page.locator('#job-workspace-pane')).toBeHidden();
  });
});
