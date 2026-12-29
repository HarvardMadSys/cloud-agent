import { type Page } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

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

test.afterEach(noUnknownCalls);

test('a sandbox stopped for inactivity keeps the box and says the next message wakes it', async ({
  page,
}) => {
  await page.setViewportSize({ width: 404, height: 685 });
  await serveSource(page, { resident_state: 'stopped' });
  await page.goto('/source');

  const box = page.getByRole('textbox', { name: 'Add a follow-up' });
  await expect(box).toBeEnabled();
  const said = 'Sending restarts the sandbox with its files.';
  const note = page.getByText(said);
  await expect(box).toHaveAccessibleDescription(new RegExp(said));
  expect((await note.boundingBox())!.height).toBeLessThanOrEqual(1);
  // Without its width, which leaves room for Send once there is text.
  const placed = async () => {
    const { x, y, height } = (await box.boundingBox())!;
    return { x, y, height };
  };
  const place = await placed();
  await box.fill('Carry on');
  // The visible line is under the box, which stays where it was.
  const line = page.locator('.ui-sandbox-note').getByText(said);
  await expect(line).toBeInViewport({ ratio: 1 });
  expect(await placed()).toEqual(place);
  expect((await line.boundingBox())!.y).toBeGreaterThan(place.y + place.height);
  await expect(box).toHaveAccessibleDescription(new RegExp(said));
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
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(404);

  await link.click();
  await expect(page).toHaveURL(/\/\?repo=fixture%2Frepository$/);
  await expect(page.getByRole('button', { name: /^Project: fixture\/repository/ })).toBeVisible();
});
