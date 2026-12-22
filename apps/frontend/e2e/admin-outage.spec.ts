import { type Page } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

const ADMIN = {
  id: 'browser-owner',
  agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
};

async function sessionRead(page: Page, failure: 'no answer' | 503 | 403) {
  const service = { up: false, reads: 0 };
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

const mark = (page: Page) =>
  page.evaluate(() => document.documentElement.setAttribute('data-kept', ''));
const kept = (page: Page) =>
  page.evaluate(() => document.documentElement.hasAttribute('data-kept'));

test.use({ viewport: { width: 1100, height: 760 } });

test.afterEach(noUnknownCalls);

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
  await page.waitForTimeout(2_500);
  expect(service.reads).toBe(1);
});
