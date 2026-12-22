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
  const note = page.getByText(/Sandbox stopped after inactivity/);
  await expect(box).toHaveAccessibleDescription(/Sandbox stopped after inactivity/);
  expect((await note.boundingBox())!.height).toBeLessThanOrEqual(1);
  const place = await box.boundingBox();
  await box.fill('Carry on');
  // On a phone the visible line is the short one, under the box, which stays where it was.
  const line = page.getByText('Sandbox stopped. Sending restarts it with its files.');
  await expect(line).toBeInViewport({ ratio: 1 });
  expect(await box.boundingBox()).toEqual(place);
  expect((await line.boundingBox())!.y).toBeGreaterThan(place!.y + place!.height);
  await expect(box).toHaveAccessibleDescription(/Sandbox stopped after inactivity/);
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
