import { type Locator, type Page } from '@playwright/test';
import { CHECK_TITLES } from '../src/app/(agents)/admin/overview/security';
import { configurationOf } from '../src/test/settings';
import { overviewAnswers } from './adminOverviewFixtures';
import { heldAdministrator, readsOf, type Read } from './adminPages';
import { expect, test } from './network-change';

/** How long the page waits for a slow read before it draws what the others answered. */
const WAITED = { timeout: 15_000 };

test('a late read finds its place kept, and the section the address names stays in view', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 420 });
  const reads = await heldAdministrator(page, 'none');
  for (const read of ['queue', 'configuration', 'tokens'] as Read[]) await reads.answer(read);
  await page.goto('/admin/security#admin-tokens');
  const section = page.locator('#admin-tokens');
  const top = async () => (await section.boundingBox())!.y;
  /** Its place on the page, however far that is scrolled. */
  const place = async () =>
    (await top()) + (await page.locator('main').evaluate((main) => main.scrollTop));
  await expect(section.getByRole('button', { name: 'Create token' })).toBeVisible(WAITED);
  await expect(section).toBeInViewport();
  for (const title of Object.values(CHECK_TITLES))
    await expect(page.getByText(title, { exact: true })).toBeAttached();
  const before = await place();

  for (const read of ['administrators', 'listed', 'grants'] as Read[]) await reads.answer(read);
  await expect(page.getByRole('list', { name: 'Administrators' })).toBeVisible();
  expect(Math.abs((await place()) - before)).toBeLessThanOrEqual(1);
  await reads.answer('security');
  await expect(page.getByRole('list', { name: 'Security checks' })).toBeAttached();
  expect(Math.abs((await place()) - before)).toBeLessThanOrEqual(1);
  await expect(section).toBeInViewport();
});

test('the section the address names is brought back once longer lists above it are read', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 420 });
  const reads = await heldAdministrator(page, 'many');
  for (const read of ['queue', 'configuration', 'tokens'] as Read[]) await reads.answer(read);
  await page.goto('/admin/security#admin-tokens');
  const section = page.locator('#admin-tokens');
  await expect(section.getByRole('button', { name: 'Create token' })).toBeVisible(WAITED);
  const landed = (await section.boundingBox())!.y;
  for (const read of ['security', 'administrators', 'listed', 'grants'] as Read[])
    await reads.answer(read);
  await expect(page.getByRole('list', { name: 'Security checks' })).toBeAttached();
  await expect
    .poll(async () => Math.abs((await section.boundingBox())!.y - landed))
    .toBeLessThanOrEqual(1);
});

/** Answers for the sign-in records, and tells what was asked of them. */
async function signInRecords(page: Page) {
  const asked: { method: string; before: string | null }[] = [];
  await page.route('**/api/v1/admin/accounts/login-events?*', (route) => {
    const request = route.request();
    const before = new URL(request.url()).searchParams.get('before');
    asked.push({ method: request.method(), before });
    return route.fulfill({
      json:
        request.method() === 'DELETE'
          ? { deleted: 1204 }
          : { before, count: 1204, oldest_at: '2025-02-03T09:00:00Z' },
    });
  });
  return asked;
}

test('the old address leads to the sign-in records, which go by the day the question names', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 420 });
  const reads = await heldAdministrator(page, 'many');
  await page.route('**/api/v1/admin/accounts/signup-domains', (route) =>
    route.fulfill({ json: { domains: [], approval_policy: 'manual' } }),
  );
  const asked = await signInRecords(page);
  for (const read of ['queue', 'configuration'] as Read[]) await reads.answer(read);
  await page.goto('/admin/users/policy#signin-records');
  await page.getByRole('link', { name: 'Delete old sign-in records on the Security page' }).click();
  await expect(page).toHaveURL(/\/admin\/security#sign-in-records$/);
  const section = page.locator('#sign-in-records');
  for (const read of ['security', 'administrators', 'listed', 'grants', 'tokens'] as Read[])
    await reads.answer(read);
  await expect(page.getByRole('list', { name: 'Security checks' })).toBeAttached();
  await expect(section).toBeInViewport({ ratio: 1 });

  await section.getByRole('button', { name: 'Delete' }).click();
  const question = page.getByRole('dialog', { name: 'Delete old sign-in records?' });
  await expect(question).toContainText('1,204 records, the oldest from 3 Feb 2025');
  await expect(question.getByRole('textbox')).toBeFocused();
  await page.keyboard.type('delete records');
  await page.keyboard.press('Enter');
  await expect(question).toBeHidden();
  await expect(page.getByText('1,204 sign-in records deleted')).toBeVisible();
  await expect(section.getByRole('button', { name: 'Delete' })).toBeFocused();
  expect(asked.map(({ method }) => method)).toEqual(['GET', 'DELETE']);
  expect(asked[1].before).toBe(asked[0].before);
});

test("each check's status, words and link begin on one baseline", async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 760 });
  const reads = await heldAdministrator(page, 'many');
  for (const read of readsOf('/admin/security')) await reads.answer(read);
  await page.goto('/admin/security');
  const checks = page.getByRole('list', { name: 'Security checks' }).getByRole('listitem');
  await expect(checks).toHaveCount(6);
  for (const check of await checks.all()) {
    // Every piece is 14px on a 20px line, so equal tops are equal baselines.
    const tops = await check.evaluate((row) =>
      [row.querySelector('[aria-hidden="true"]')!.nextSibling!, ...row.querySelectorAll('p, a')]
        .slice(0, 3)
        .map((node) => {
          const range = document.createRange();
          range.selectNodeContents(node);
          return range.getClientRects()[0].top;
        }),
    );
    expect(tops).toHaveLength(3);
    expect(Math.max(...tops) - Math.min(...tops)).toBeLessThan(0.5);
  }
});

test('with only the site key of the captcha empty, its check opens that field, focused', async ({
  page,
}) => {
  const checks = overviewAnswers()['/admin/agent/overview/security-checks'];
  const reads = await heldAdministrator(page, 'none', {
    configuration: configurationOf({
      'application/accounts.turnstile_secret_key': { configured: true },
    }),
    security: {
      ...checks,
      checks: checks.checks.map((check) =>
        check.id === 'captcha' ? { ...check, site_key_set: false } : check,
      ),
    },
  });
  for (const read of new Set([...readsOf('/admin/security'), ...readsOf('/admin/settings')]))
    await reads.answer(read);
  await page.goto('/admin/security');
  await page.getByRole('link', { name: 'Captcha settings' }).click();
  const field = 'accounts.turnstile_site_key';
  await expect(page).toHaveURL(
    (url) => url.pathname === '/admin/settings/sign-in' && url.hash === `#${field}`,
  );
  await expect(page.locator(`[id="setting-${field}"]`)).toBeFocused();
});

test.describe('under a finger', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('the sign-in records and their question have room for a finger', async ({ page }) => {
    const reads = await heldAdministrator(page, 'many');
    await signInRecords(page);
    for (const read of readsOf('/admin/security')) await reads.answer(read);
    await page.goto('/admin/security#sign-in-records');
    const section = page.locator('#sign-in-records');
    const small = async (place: Locator) => {
      const heights = await place
        .locator('input, button')
        .evaluateAll((all) => all.map((one) => one.getBoundingClientRect().height));
      // A dialog that is not there yet has none.
      return heights.length === 0 ? null : heights.filter((height) => height < 44).length;
    };
    await expect(section).toBeInViewport({ ratio: 1 });
    expect(await small(section.locator('form'))).toBe(0);
    // The answer to a wrong number, under the last row of the page, is in view.
    await section.getByRole('textbox').fill('0');
    await section.getByRole('button', { name: 'Delete' }).tap();
    await expect(section.getByRole('alert')).toBeInViewport({ ratio: 1 });
    await section.getByRole('textbox').fill('90');
    await section.getByRole('button', { name: 'Delete' }).tap();
    const question = page.getByRole('dialog', { name: 'Delete old sign-in records?' });
    // It grows to its size as it opens.
    await expect.poll(() => small(question)).toBe(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0);
  });

  test('each link is 44px tall, and none covers another', async ({ page }) => {
    const reads = await heldAdministrator(page, 'many');
    for (const read of [
      'queue',
      'configuration',
      'security',
      'administrators',
      'listed',
      'grants',
      'tokens',
    ] as Read[])
      await reads.answer(read);
    await page.goto('/admin/security');
    await expect(page.getByRole('list', { name: 'Administrators' })).toBeVisible();
    const links = await page
      .getByRole('region', { name: /^(Checks|Administrators)$/ })
      .getByRole('link')
      .evaluateAll((all) =>
        all.map((link) => {
          const { x, y, width, height } = link.getBoundingClientRect();
          return { name: link.getAttribute('aria-label') ?? link.textContent, x, y, width, height };
        }),
      );
    // Seven of the checks, one of them with two; the setting twice; two names.
    expect(links).toHaveLength(11);
    expect(links.filter(({ height }) => height < 44)).toEqual([]);
    const covered = links.flatMap((one, index) =>
      links
        .slice(index + 1)
        .filter(
          (two) =>
            one.x < two.x + two.width &&
            two.x < one.x + one.width &&
            one.y + one.height > two.y + 1 &&
            two.y + two.height > one.y + 1,
        )
        .map((two) => `${one.name} and ${two.name}`),
    );
    expect(covered).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0);
  });
});
