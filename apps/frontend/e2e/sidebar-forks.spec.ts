import type { Locator, Page } from '@playwright/test';
import { ago, configure, noUnknownCalls } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

// A family of three levels beside a task without forks (`sidebar/sidebarTree.ts`).
const JOBS = {
  source: { title: 'Rework the landing page for the public launch', updated_at: ago(7200) },
  hero: {
    title: 'Try a shorter hero section with one call to action',
    forked_from_job_id: 'source',
    updated_at: ago(3600),
  },
  copy: {
    title: 'Rewrite the hero copy for researchers',
    forked_from_job_id: 'hero',
    state: 'running',
    conversation_state: 'running',
    updated_at: ago(120),
  },
  footer: { title: 'Footer links', forked_from_job_id: 'source', updated_at: ago(5400) },
  other: { title: 'Upgrade the test runner', updated_at: ago(600) },
};

test.beforeEach(async ({ request }) => {
  await configure(request, { jobs: JOBS });
});
test.afterEach(noUnknownCalls);

const sidebar = (page: Page) => page.locator('#agents-sidebar');
const row = (page: Page, id: keyof typeof JOBS) => sidebar(page).locator(`a[href="/${id}"]`);
const chevron = (page: Page, id: keyof typeof JOBS) =>
  sidebar(page).getByRole('button', { name: `Forks of ${JOBS[id].title}`, exact: true });
/** The tasks listed, from the top. */
const order = (page: Page) =>
  sidebar(page)
    .locator('a[href]')
    .evaluateAll(
      (links, ids) =>
        links.map((link) => link.getAttribute('href')!.slice(1)).filter((id) => ids.includes(id)),
      Object.keys(JOBS),
    );
const box = async (locator: Locator) => (await locator.boundingBox())!;
const title = (page: Page, id: keyof typeof JOBS) => row(page, id).getByText(JOBS[id].title);

test('forks stand under their task, one step further in for each level', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/other');
  // Work in a fork of a fork puts the whole family first.
  await expect.poll(() => order(page)).toEqual(['source', 'hero', 'copy', 'footer', 'other']);
  await settled(sidebar(page));
  const left = (id: keyof typeof JOBS) =>
    title(page, id).evaluate((el) => el.getClientRects()[0].x);
  const base = await left('other');
  expect(await left('source')).toBe(base);
  expect((await left('hero')) - base).toBe(12);
  expect((await left('copy')) - base).toBe(24);
  expect((await left('footer')) - base).toBe(12);
  const plain = await box(row(page, 'other'));
  for (const id of ['source', 'hero', 'copy'] as const) {
    const parent = await box(row(page, id));
    expect([parent.x, parent.width, parent.height]).toEqual([plain.x, plain.width, plain.height]);
  }
  await expect(row(page, 'copy')).toHaveAccessibleName(
    `${JOBS.copy.title}, a fork of ${JOBS.hero.title}`,
  );
});

test('the chevron stays clear of the title and of the buttons that show on hover', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  for (const width of ['288', '180']) {
    await page.goto('/other');
    await page.evaluate((value) => localStorage.setItem('agents.sidebar.width', value), width);
    await page.reload();
    await expect(chevron(page, 'hero')).toBeVisible();
    await settled(sidebar(page));
    const atRest = await box(chevron(page, 'hero'));
    const text = await box(title(page, 'hero'));
    expect(text.width).toBeGreaterThan(48);
    expect(text.x + text.width).toBeLessThanOrEqual(atRest.x + 1);
    await row(page, 'hero').hover();
    const family = row(page, 'hero').locator('..');
    await expect(family.getByRole('button', { name: /^More actions/ })).toHaveCSS('opacity', '1');
    expect(await box(chevron(page, 'hero'))).toEqual(atRest);
    for (const button of await family.getByRole('button').all()) {
      const name = await button.getAttribute('aria-label');
      if (name?.startsWith('Forks of') || !(await button.isVisible())) continue;
      expect((await box(button)).x, name!).toBeGreaterThanOrEqual(atRest.x + atRest.width);
    }
  }
});

test('a fold hides the family, shows its running fork, and outlasts a reload', async ({ page }) => {
  await page.goto('/other');
  const fold = chevron(page, 'source');
  await expect(fold).toHaveAttribute('aria-expanded', 'true');
  await expect(row(page, 'source')).toHaveAccessibleDescription(/^Unread result\. Done/);
  await row(page, 'source').focus();
  await page.keyboard.press('Tab');
  await expect(fold).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(fold).toHaveAttribute('aria-expanded', 'false');
  await expect.poll(() => order(page)).toEqual(['source', 'other']);
  await expect(page).toHaveURL(/\/other$/);
  await expect(row(page, 'source')).toHaveAccessibleDescription(
    /^A fork is running\. A fork has an unread result\. This task: Unread result\. Done/,
  );
  await expect(row(page, 'source').getByRole('img')).toHaveAttribute('data-mark', 'unread');

  await page.reload();
  await expect(fold).toHaveAttribute('aria-expanded', 'false');
  expect(await order(page)).toEqual(['source', 'other']);

  // Opening a task inside brings it back into view.
  await page.goto('/footer');
  await expect(row(page, 'footer')).toHaveAttribute('aria-current', 'page');
  await expect.poll(() => order(page)).toEqual(['source', 'hero', 'copy', 'footer', 'other']);
  await fold.click();
  await expect.poll(() => order(page)).toEqual(['source', 'other']);
});

test.describe('in a phone’s drawer', () => {
  test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });

  test('the chevron folds under a finger, and the row still opens the task', async ({ page }) => {
    // Read, so that no task is taken out of its family to be listed first.
    await page.route('**/v1/agent/conversations/read-receipts**', async (route) => {
      const answer = await route.fetch();
      const receipts = Object.keys(JOBS).map((id) => ({
        thread_id: `thread-${id}`,
        job_id: id,
        turn_no: 1,
        attempt_id: 1,
      }));
      await route.fulfill({ json: { ...(await answer.json()), receipts } });
    });
    await page.goto('/other');
    await page.locator('#agents-sidebar-toggle').tap();
    const fold = chevron(page, 'source');
    await expect(fold).toBeVisible();
    await settled(sidebar(page));
    const target = await box(fold);
    expect(target.width).toBeGreaterThanOrEqual(44);
    expect(target.height).toBeGreaterThanOrEqual(44);
    // Clear of the mark at the row's end.
    const end = await box(row(page, 'source'));
    expect(target.x + target.width).toBeLessThanOrEqual(end.x + end.width - 28 + 1);
    await fold.tap();
    await expect.poll(() => order(page)).toEqual(['source', 'other']);
    await expect(sidebar(page)).toBeVisible();
    await fold.tap();
    await expect.poll(() => order(page)).toEqual(['source', 'hero', 'copy', 'footer', 'other']);
    await row(page, 'hero').tap({ position: { x: 60, y: 20 } });
    await expect(page).toHaveURL(/\/hero$/);
  });
});
