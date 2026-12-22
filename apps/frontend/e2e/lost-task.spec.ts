import { type APIRequestContext, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// A task found after a while, in a real browser: with its sandbox stopped for
// inactivity the message box stays and says the next message wakes it; with
// its agent's session lost the box gives way to one link, which must fit a
// phone and open New task in the same repository.
async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

/** Serve the fixture's `source` task, in its own reads and its thread's, with `fields`. */
async function serveSource(page: Page, fields: Record<string, unknown>) {
  await page.route(/\/api\/v1\/agent\/jobs\/source(\/thread)?(\?.*)?$/, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    const json = Array.isArray(body.jobs)
      ? { ...body, jobs: body.jobs.map((job: object) => ({ ...job, ...fields })) }
      : { ...body, ...fields };
    await route.fulfill({ response, json });
  });
}

const STOPPED_THEN_LOST = {
  state: 'cancelled',
  detail: 'cancelled by owner',
  conversation_state: 'idle',
  context_status: 'live',
  native_state: 'lost',
  resident_state: 'lost',
};

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

test('a sandbox stopped for inactivity keeps the box and says the next message wakes it', async ({
  page,
}) => {
  await page.setViewportSize({ width: 404, height: 685 });
  await serveSource(page, { resident_state: 'stopped' });
  await page.goto('/source');

  const box = page.getByRole('textbox', { name: 'Add a follow-up' });
  await expect(box).toBeEnabled();
  // Until the reader writes, the note only describes the box and takes no room.
  const note = page.getByText(/sandbox stopped after a period of inactivity/);
  await expect(box).toHaveAccessibleDescription(/sandbox stopped after a period of inactivity/);
  expect((await note.boundingBox())!.height).toBeLessThanOrEqual(1);
  await box.fill('Carry on');
  await expect(note).toBeInViewport({ ratio: 1 });
  // Above the box it describes, not under the transcript.
  expect((await note.boundingBox())!.y).toBeLessThan((await box.boundingBox())!.y);
});

test('a lost task offers one link in place of the box, which fits a phone and keeps the repository', async ({
  page,
}) => {
  await page.setViewportSize({ width: 404, height: 685 });
  await serveSource(page, STOPPED_THEN_LOST);
  await page.goto('/source');

  const progress = page.getByRole('region', { name: 'Task progress' });
  await expect(progress.getByText(/sandbox was deleted, or lost with the server/)).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Add a follow-up' })).toHaveCount(0);
  const link = page.getByRole('link', { name: 'Continue in a new task' });
  await expect(link).toBeInViewport({ ratio: 1 });
  // Nothing in the page scrolls sideways on a phone.
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(404);

  await link.click();
  await expect(page).toHaveURL(/\/\?repo=fixture%2Frepository$/);
  await expect(page.getByRole('button', { name: /^Project: fixture\/repository/ })).toBeVisible();
});
