import { type Page } from '@playwright/test';
import { ADMIN_TABS, routeAdmin } from './adminTabFixtures';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

// An admin page reads its lists again on timers (`usePoll`). None runs while the tab is hidden, and
// coming back sends the reads that fell due, each once.

/** The last reads that Admin sends ahead of any click. */
const AHEAD = ['/v1/admin/accounts/signup-domains', '/v1/admin/account-mail'];
const POLLED = ADMIN_TABS.filter(({ name }) =>
  ['Servers', 'Sandboxes', 'Measurements', 'Settings'].includes(name),
).map((tab) =>
  // Of its two views, the one with the switch and the samples is read again.
  tab.name === 'Measurements'
    ? { ...tab, path: '/admin/measurements?view=samples', answered: '4,321' }
    : tab,
);

const setHidden = (page: Page, hidden: boolean) =>
  page.evaluate((value) => {
    Object.defineProperty(document, 'hidden', { configurable: true, value });
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      value: value ? 'hidden' : 'visible',
    });
    document.dispatchEvent(new Event('visibilitychange'));
  }, hidden);

test.afterEach(noUnknownCalls);

for (const { name, path, answered } of POLLED) {
  test(`coming back to ${name} reads each of its lists once`, async ({ page }) => {
    await page.clock.install();
    const asked = await routeAdmin(page, () => Promise.resolve());
    const lists: string[] = [];
    page.on('request', (request) => {
      const { pathname, search } = new URL(request.url());
      // Sandboxes reads one path for its list and for each of the counts over it.
      if (/^\/api\/(v1\/)?admin\//.test(pathname))
        lists.push(pathname.endsWith('/sandboxes') ? pathname + search : pathname);
    });
    await page.goto(path);
    await expect(page.locator('#agents-workspace')).toContainText(answered);
    await expect.poll(() => AHEAD.filter((read) => !asked.includes(read))).toEqual([]);

    await setHidden(page, true);
    asked.length = 0;
    lists.length = 0;
    await page.clock.runFor(150_000);
    expect(asked).toEqual([]);

    await setHidden(page, false);
    await expect.poll(() => asked.length).toBeGreaterThan(1);
    // Within the shortest pace, so that no second read is due.
    await page.clock.runFor(2_000);
    expect([...lists].sort()).toEqual([...new Set(lists)].sort());
  });
}
