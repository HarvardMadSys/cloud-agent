import { noUnknownCalls } from './fixture';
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

for (const width of [1280, 390]) {
  test(`a task's side chats are listed, stopped and deleted at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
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
    await page.goto('/source');
    await page.getByRole('button', { name: 'Open workspace' }).click();

    await page.getByRole('button', { name: 'Side chats, 1 running' }).click();
    const menu = page.getByRole('menu', { name: 'Side chats' });
    const box = (await menu.boundingBox())!;
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(width);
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
}
