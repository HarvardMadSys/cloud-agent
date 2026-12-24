import { type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';
import { NO_SESSION } from './session';

// Tilted in 3D, Chromium painted the demo flat but hit-tested it in perspective, so a click on a
// tab missed it.

const DEMO =
  'The Browser Regression Fixture workspace: a task list, the chat with the agent, and the changes it made';

const OPTIONS = {
  signup_enabled: true,
  phone_signup_enabled: false,
  email_delivery: true,
  require_email_verification: true,
  phone: { enabled: false, default_country_code: '' },
  turnstile_site_key: '',
  terms_url: '',
  terms_text: 'Be kind.',
  setup_required: false,
  max_accounts_per_browser: 5,
};

test.use({ storageState: NO_SESSION });

test.beforeEach(async ({ page }) => {
  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({ status: 401, json: { detail: 'Not signed in' } }),
  );
  await page.route('**/api/v1/auth/options', (route) => route.fulfill({ json: OPTIONS }));
  await page.route('**/api/v1/auth/config', (route) =>
    route.fulfill({ json: { signup_enabled: true } }),
  );
});

test('the code of the page is fetched with its HTML, and the browser blocks none of it', async ({
  page,
}) => {
  const blocked: string[] = [];
  page.on('console', (message) => {
    if (/Content Security Policy/.test(message.text())) blocked.push(message.text());
  });
  page.on('requestfailed', (request) => {
    if (request.failure()?.errorText === 'csp') blocked.push(request.url());
  });
  const html = await (await page.goto('/'))!.text();
  await expect(page.getByRole('group', { name: DEMO, exact: true })).toBeVisible();
  await page.waitForLoadState('networkidle');
  expect(blocked).toEqual([]);

  // Next's runtime, and the page itself, which is in a chunk of its own.
  const links = html.match(/<link[^>]*as="script"[^>]*>/g) ?? [];
  expect(links.length).toBeGreaterThan(1);
  for (const link of links) expect(link).toMatch(/ nonce="[^"]+"/);
});

/** Whether the tab's visible centre, which a pointer would press, hits the tab itself. */
async function hitsItself(tab: Locator) {
  return tab.evaluate((element) => {
    const box = element.getBoundingClientRect();
    const x = box.left + box.width / 2;
    const y = box.top + box.height / 2;
    const hit = document.elementFromPoint(x, y);
    return x >= 0 && x <= window.innerWidth && (hit === element || element.contains(hit));
  });
}

async function openFinishedDemo(page: Page) {
  await page.goto('/');
  await page.getByRole('button', { name: /Review the result/ }).click();
  await expect(page.locator('[data-demo="pr-row"]')).toHaveAttribute('data-state', 'opened');
  return page.getByRole('group', { name: DEMO, exact: true });
}

for (const reducedMotion of ['no-preference', 'reduce'] as const) {
  for (const width of [1101, 1280, 1440, 1920]) {
    test.describe(`the demo at ${width}px, motion ${reducedMotion}`, () => {
      test.use({ viewport: { width, height: 900 }, reducedMotion });

      test('a normal click selects each workspace view', async ({ page }) => {
        const demo = await openFinishedDemo(page);
        const window = demo.locator('[data-demo="window"]');
        await window.scrollIntoViewIfNeeded();
        await expect(window).toBeInViewport({ ratio: 0.99 });
        const views = demo.getByRole('tablist', { name: 'Workspace views' });
        for (const name of ['Files', 'Terminal', 'Git']) {
          const tab = views.getByRole('tab', { name });
          await expect.poll(() => hitsItself(tab)).toBe(true);
          await tab.click();
          await expect(tab).toHaveAttribute('aria-selected', 'true');
          await expect(demo.getByRole('tabpanel')).toHaveAccessibleName(name);
        }
      });
    });
  }
}

test.describe('the demo from the keyboard', () => {
  test.use({ viewport: { width: 1280, height: 900 } });

  test('tabs into the views and selects them with the arrow keys', async ({ page }, info) => {
    const demo = await openFinishedDemo(page);
    const views = demo.getByRole('tablist', { name: 'Workspace views' });
    const tab = (name: string) => views.getByRole('tab', { name });

    await page.getByRole('button', { name: 'See it work' }).focus();
    await page.keyboard.press('Tab');
    await expect(tab('Git')).toBeFocused();
    await expect(tab('Git')).toHaveAttribute('aria-selected', 'true');
    await expect(tab('Git')).toBeInViewport({ ratio: 1 });

    await page.keyboard.press('ArrowRight');
    await expect(tab('Terminal')).toBeFocused();
    await expect(tab('Terminal')).toHaveAttribute('aria-selected', 'true');
    await expect(demo.getByRole('tabpanel')).toHaveAccessibleName('Terminal');
    await page.keyboard.press('ArrowRight');
    await expect(tab('Files')).toBeFocused();
    await expect(tab('Files')).toBeInViewport({ ratio: 1 });
    await page.keyboard.press('Home');
    await expect(tab('Git')).toBeFocused();
    await page.keyboard.press('ArrowLeft');
    await expect(tab('Files')).toHaveAttribute('aria-selected', 'true');
    await expect(demo.getByRole('tabpanel')).toHaveAccessibleName('Files');
    await page.screenshot({ path: info.outputPath('demo-keyboard.png') });

    await page.keyboard.press('Tab');
    await expect(demo.getByRole('tabpanel', { name: 'Files' })).toBeFocused();
  });
});

const LOCALES = [
  { locale: 'en', signUp: 'Sign up', signIn: 'Sign in' },
  { locale: 'zh-CN', signUp: '注册', signIn: '登录' },
] as const;

for (const width of [320, 375, 390]) {
  for (const { locale, signUp, signIn } of LOCALES) {
    test.describe(`the signed-out header on a ${width}px phone in ${locale}`, () => {
      test.use({ viewport: { width, height: 740 }, isMobile: true, hasTouch: true });

      test('keeps its account links on screen, with no language or theme switch', async ({
        page,
      }) => {
        await page.addInitScript((value) => {
          window.localStorage.setItem('agents.locale', value);
        }, locale);
        await page.goto('/');
        const nav = page.locator('header nav');
        const up = nav.getByRole('link', { name: signUp, exact: true });
        await expect(up).toBeVisible();
        await expect(nav.getByRole('link', { name: signIn, exact: true })).toBeVisible();
        const box = await up.boundingBox();
        expect(box && box.x + box.width).toBeLessThanOrEqual(width);
        const product = await page.locator('[data-demo="window"]').boundingBox();
        expect(product && product.y).toBeLessThan(500);
        await expect(page.locator('header').getByRole('button')).toHaveCount(0);

        for (const path of ['/login', '/signup', '/forgot-password']) {
          await page.goto(path);
          await expect(page.locator('main form, main [role="status"]').first()).toBeVisible();
          await expect(page.locator('header').getByRole('button')).toHaveCount(0);
          await expect
            .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
            .toBeLessThanOrEqual(width);
        }
      });
    });
  }
}

test('the light over the page follows the mouse', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  const light = () =>
    page
      .locator('.ui-page-glow')
      .evaluate((glow) =>
        Number.parseFloat(getComputedStyle(glow).getPropertyValue('--ui-glow-x')),
      );
  expect(await light()).toBe(16);
  const { width } = page.viewportSize()!;
  await page.mouse.move(width * 0.9, 300);
  await expect.poll(light).toBeGreaterThan(80);
});
