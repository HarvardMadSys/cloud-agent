import { type Page } from '@playwright/test';
import { expect, test } from './network-change';

// An admin page in the production build while the service cannot confirm the
// session: the admin sections stay, the page tries again by itself and opens
// when the service answers, all without a reload.

const ADMIN = {
  id: 'browser-owner',
  agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
};

/** The session read fails as `failure` says until `service.up`. */
async function sessionRead(page: Page, failure: 'no answer' | 503 | 403) {
  const service = { up: false, reads: 0 };
  // The admin pages' own reads are not part of this test.
  await page.route('**/api/admin/**', (route) =>
    route.fulfill({ status: 503, json: { detail: 'Not part of this test' } }),
  );
  await page.route('**/api/v1/admin/**', (route) =>
    route.fulfill({ status: 503, json: { detail: 'Not part of this test' } }),
  );
  await page.route('**/api/v1/session/me', (route) => {
    service.reads += 1;
    if (service.up) return route.fulfill({ json: ADMIN });
    if (failure === 'no answer') return route.abort('connectionrefused');
    if (failure === 503)
      return route.fulfill({ status: 503, contentType: 'text/html', body: 'Service Unavailable' });
    return route.fulfill({ status: 403, json: { detail: 'Forbidden' } });
  });
  return service;
}

const sections = (page: Page) => page.getByRole('navigation', { name: 'Admin sections' });

/** Marks the document, so a test can tell it was never reloaded. */
const mark = (page: Page) =>
  page.evaluate(() => document.documentElement.setAttribute('data-kept', ''));
const kept = (page: Page) =>
  page.evaluate(() => document.documentElement.hasAttribute('data-kept'));

test.use({ viewport: { width: 1100, height: 760 } });

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  const state = await (await request.get('/__fixture/state')).json();
  expect(state.unknown).toEqual([]);
});

test('the sections stay while the service is down, and the page opens by itself', async ({
  page,
}) => {
  const service = await sessionRead(page, 'no answer');
  await page.goto('/admin/usage');
  await expect(page.getByRole('heading', { name: 'Cannot reach the Agent service' })).toBeVisible();
  await expect(page.getByText(/^Trying again in \d+ s\./)).toBeVisible();
  await expect(sections(page).getByRole('link', { name: 'Usage' })).toHaveAttribute(
    'aria-current',
    'page',
  );
  await mark(page);

  // The sections still lead to the other pages.
  await sections(page).getByRole('link', { name: 'Audit log' }).click();
  await expect(page).toHaveURL(/\/admin\/audit$/);
  await expect(sections(page).getByRole('link', { name: 'Audit log' })).toHaveAttribute(
    'aria-current',
    'page',
  );
  await expect(page.getByRole('heading', { name: 'Cannot reach the Agent service' })).toBeVisible();
  await expect(page.getByRole('status')).toHaveText(/^Tried again \d+ times?\.$/);

  service.up = true;
  await expect(page.getByText('Who did what, to whom, and what came of it.')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Cannot reach the Agent service' })).toBeHidden();
  expect(await kept(page)).toBe(true);
});

test('Try again opens the page once the service is back', async ({ page }) => {
  const service = await sessionRead(page, 503);
  await page.goto('/admin/usage');
  await expect(page.getByRole('alert').filter({ hasText: 'failed with HTTP 503' })).toBeVisible();
  await mark(page);

  service.up = true;
  await page.getByRole('button', { name: 'Try again' }).click();
  await expect(page.getByText(/^Review the token usage agents reported/)).toBeVisible();
  expect(await kept(page)).toBe(true);
});

test('a refused session offers sign-in and does not try again by itself', async ({ page }) => {
  const service = await sessionRead(page, 403);
  await page.goto('/admin/usage');
  await expect(page.getByRole('heading', { name: 'Session not accepted' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Sign in again' })).toHaveAttribute(
    'href',
    '/login?return_to=%2Fadmin%2Fusage',
  );
  await expect(sections(page)).toBeVisible();
  // Longer than the first automatic wait of a service that cannot be reached.
  await page.waitForTimeout(2_500);
  expect(service.reads).toBe(1);
});
