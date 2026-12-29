import { CHECK_TITLES } from '../src/app/(agents)/admin/overview/security';
import { heldAdministrator, type Read } from './adminPages';
import { expect, test } from './network-change';

/** How long the page waits for a slow read before it draws what the others answered. */
const WAITED = { timeout: 15_000 };

test('a late read finds its place kept, and the section the address names stays in view', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 420 });
  const reads = await heldAdministrator(page, 'none');
  for (const read of ['queue', 'settings', 'tokens'] as Read[]) await reads.answer(read);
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
  for (const read of ['queue', 'settings', 'tokens'] as Read[]) await reads.answer(read);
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

test.describe('under a finger', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('each link is 44px tall, and none covers another', async ({ page }) => {
    const reads = await heldAdministrator(page, 'many');
    for (const read of [
      'queue',
      'settings',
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
