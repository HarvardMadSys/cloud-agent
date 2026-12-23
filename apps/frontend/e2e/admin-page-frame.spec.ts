import { type Page } from '@playwright/test';
import { ADMIN_DETAILS, ADMIN_TABS, routeAdmin } from './adminTabFixtures';
import { expect, test } from './network-change';

// Every admin page scrolls with the app's main column and has no scroll box of its own, so what
// sticks on a page sticks to the window, and a phone never scrolls one sideways.

const OTHERS = [
  { name: 'Teams', path: '/admin/users/teams', answered: 'Fixture team' },
  { name: 'Sign-up policy', path: '/admin/users/policy', answered: 'Older than' },
  { name: 'Mail', path: '/admin/users/mail', answered: 'No messages yet.' },
  { name: 'GitHub App', path: '/admin/settings/github-app', answered: 'Back to Integrations' },
];

/** The boxes around the page's heading that scroll, or would once their content is larger. */
const scrollers = (page: Page) =>
  page.getByRole('heading', { level: 1 }).evaluate((heading) => {
    const found: string[] = [];
    for (let at = heading.parentElement; at; at = at.parentElement) {
      const { overflowX, overflowY } = getComputedStyle(at);
      if (/auto|scroll/.test(`${overflowX} ${overflowY}`)) found.push(at.id || at.className);
    }
    return found;
  });

for (const width of [390, 1280])
  test.describe(`${width} px wide`, () => {
    test.use({ viewport: { width, height: 760 } });
    for (const { name, path, answered } of [...ADMIN_TABS, ...OTHERS, ...ADMIN_DETAILS])
      test(`${name} scrolls with the main column alone, and not sideways`, async ({ page }) => {
        await routeAdmin(page);
        await page.goto(path);
        await expect(page.getByRole('main').getByText(answered).first()).toBeVisible();
        expect(await scrollers(page)).toEqual(['agents-workspace']);
        const beyond = await page
          .locator('#agents-workspace')
          .evaluate((main) => main.scrollWidth - main.clientWidth);
        expect(beyond, 'how far the page scrolls sideways').toBe(0);
      });
  });
