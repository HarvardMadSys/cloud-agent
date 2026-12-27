import { type Locator, type Page } from '@playwright/test';
import { USE_CASE } from './fixture';
import { expect, test } from './network-change';
import { NO_SESSION } from './session';

const CLAUSE = 'This placeholder clause stands in for the text a deployment publishes. '
  .repeat(5)
  .trim();
const SECTIONS = Array.from(
  { length: 24 },
  (_, index) => `${index + 1}. Example section ${index + 1}. ${CLAUSE}`,
);
const TERMS = ['Last updated: January 1, 2026.', ...SECTIONS].join('\n\n');
async function serve(page: Page, sent: unknown[], changes: object = {}) {
  await page.route('**/api/v1/auth/config', (route) =>
    route.fulfill({ json: { signup_enabled: true } }),
  );
  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({ status: 401, json: { detail: 'Not signed in' } }),
  );
  await page.route('**/api/v1/auth/options', (route) =>
    route.fulfill({
      json: {
        signup_enabled: true,
        phone_signup_enabled: false,
        email_delivery: true,
        require_email_verification: true,
        phone: { enabled: false, default_country_code: '' },
        turnstile_site_key: '',
        terms_url: '',
        terms_text: TERMS,
        setup_required: false,
        max_accounts_per_browser: 5,
        ...changes,
      },
    }),
  );
  await page.route('**/api/v1/auth/signup', (route) => {
    sent.push(route.request().postDataJSON());
    return route.fulfill({ json: { ok: true } });
  });
}

const fitsWidth = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);

test.use({ storageState: NO_SESSION });

test('sign-up Terms are read to the end by keyboard and agreed to without leaving the form', async ({
  page,
}, info) => {
  const sent: unknown[] = [];
  await serve(page, sent);
  await page.goto('/signup');
  const dialog = page.getByRole('dialog', { name: 'Terms of Service' });
  const text = dialog.getByRole('region', { name: 'Terms of Service text' });
  const agree = dialog.getByRole('button', { name: 'Agree', exact: true });
  await expect(text).toBeFocused();
  await expect(dialog.getByText('Last updated: January 1, 2026.')).toBeVisible();
  await expect(agree).toBeDisabled();
  await page.screenshot({ path: info.outputPath('terms-dialog-start.png') });

  await page.keyboard.press('PageDown');
  await expect(agree).toBeDisabled();
  await page.keyboard.press('End');
  await expect(agree).toBeEnabled();
  await expect(dialog.getByText('You have reached the end of the Terms.')).toBeVisible();

  for (let step = 0; step < 6; step += 1) {
    await page.keyboard.press('Tab');
    expect(
      await page.evaluate(() =>
        Boolean(document.querySelector('[role="dialog"]')?.contains(document.activeElement)),
      ),
    ).toBe(true);
  }
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  const opener = page.getByRole('button', { name: 'Read and agree', exact: true });
  await expect(opener).toBeFocused();
  await expect(page).toHaveURL(/\/signup$/);

  await page.getByLabel(USE_CASE, { exact: true }).fill('Research tooling');
  await page.getByLabel('Email', { exact: true }).fill('new@example.test');
  await page.getByLabel('Password', { exact: true }).fill('Example123');
  await page.getByLabel('Confirm password', { exact: true }).fill('Example123');
  await expect(page.getByRole('button', { name: 'Create account', exact: true })).toBeDisabled();

  await opener.click();
  await expect(agree).toBeEnabled();
  await agree.click();
  await expect(dialog).toBeHidden();
  await expect(page.getByText('You agreed to the Terms of Service.')).toBeVisible();
  await expect(page.getByLabel('Email', { exact: true })).toHaveValue('new@example.test');
  await expect(page.getByLabel(USE_CASE, { exact: true })).toHaveValue('Research tooling');
  expect(sent).toEqual([]);
  await page.getByRole('button', { name: 'Create account', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Check your email' })).toBeVisible();
  expect(sent).toEqual([
    {
      email: 'new@example.test',
      password: 'Example123',
      use_case: 'Research tooling',
      accepted_tos: true,
    },
  ]);
});

/**
 * Inside the viewport, and what the page hit-tests at its centre, not merely present in the DOM.
 */
function onScreen(locator: Locator) {
  return locator.evaluate((element) => {
    const rect = element.getBoundingClientRect();
    if (!rect.width || !rect.height) return false;
    if (rect.top < 0 || rect.left < 0) return false;
    if (rect.bottom > window.innerHeight || rect.right > window.innerWidth) return false;
    const hit = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
    return Boolean(hit && (hit === element || element.contains(hit)));
  });
}

for (const viewport of [
  { name: 'phone', width: 390, height: 844 },
  // A 1280×720 window at 200% zoom.
  { name: 'zoomed', width: 640, height: 360 },
]) {
  test(`the sign-up Terms dialog keeps its title and actions on a ${viewport.name} screen`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    await serve(page, []);
    await page.goto('/signup');
    const dialog = page.getByRole('dialog', { name: 'Terms of Service' });
    const text = dialog.getByRole('region', { name: 'Terms of Service text' });
    const agree = dialog.getByRole('button', { name: 'Agree', exact: true });
    const fixed = [
      dialog.getByRole('heading', { name: 'Terms of Service' }),
      dialog.getByRole('button', { name: 'Close' }),
      dialog.getByRole('button', { name: 'Disagree', exact: true }),
      agree,
    ];
    await expect(text).toBeFocused();
    await expect(agree).toBeDisabled();
    for (const control of fixed) expect(await onScreen(control)).toBe(true);
    const box = (await dialog.boundingBox())!;
    expect(box.x >= 0 && box.y >= 0).toBe(true);
    expect(box.x + box.width).toBeLessThanOrEqual(viewport.width);
    expect(box.y + box.height).toBeLessThanOrEqual(viewport.height);
    expect(await fitsWidth(page)).toBe(true);
    expect(await dialog.evaluate((node) => node.scrollHeight <= node.clientHeight)).toBe(true);
    await page.screenshot({ path: info.outputPath(`terms-dialog-${viewport.name}.png`) });

    await page.keyboard.press('End');
    await expect(agree).toBeEnabled();
    for (const control of fixed) expect(await onScreen(control)).toBe(true);
    await page.screenshot({ path: info.outputPath(`terms-dialog-${viewport.name}-end.png`) });
    await agree.click();
    await expect(page.getByText('You agreed to the Terms of Service.')).toBeVisible();
  });

  test(`the sign-up Terms dialog reaches its end by wheel on a ${viewport.name} screen`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    await serve(page, []);
    await page.goto('/signup');
    const dialog = page.getByRole('dialog', { name: 'Terms of Service' });
    const agree = dialog.getByRole('button', { name: 'Agree', exact: true });
    await dialog.getByRole('region', { name: 'Terms of Service text' }).hover();
    for (let turn = 0; turn < 60 && (await agree.isDisabled()); turn += 1)
      await page.mouse.wheel(0, 600);
    await expect(agree).toBeEnabled();
    expect(await onScreen(agree)).toBe(true);
  });
}

const STATEMENTS = [
  { id: 'age', label: { en: 'I confirm that I am at least 18 years old.' } },
  { id: 'terms', label: { en: 'I agree to the Terms of Service.' } },
  {
    id: 'research',
    label: { en: `I take part in the study. ${CLAUSE.slice(0, 120)}` },
  },
  { id: 'sharing', label: { en: `I agree to the sharing. ${CLAUSE.slice(0, 160)}` } },
];

for (const viewport of [
  { name: 'desktop', width: 1280, height: 800 },
  { name: 'phone', width: 390, height: 844 },
]) {
  test(`each statement after the Terms is ticked before Agree on a ${viewport.name} screen`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    await serve(page, [], { signup_confirmations: STATEMENTS });
    await page.goto('/signup');
    const dialog = page.getByRole('dialog', { name: 'Terms of Service' });
    const agree = dialog.getByRole('button', { name: 'Agree', exact: true });
    await expect(dialog.getByRole('region', { name: 'Terms of Service text' })).toBeFocused();
    await page.keyboard.press('End');
    await expect(dialog.getByText('Confirm each statement to agree.')).toBeVisible();
    const boxes = dialog.getByRole('checkbox');
    await expect(boxes).toHaveCount(4);
    for (const box of await boxes.all()) {
      await expect(agree).toBeDisabled();
      await box.check();
    }
    await expect(agree).toBeEnabled();
    expect(await onScreen(agree)).toBe(true);
    expect(await fitsWidth(page)).toBe(true);
    await page.screenshot({ path: info.outputPath(`confirmations-${viewport.name}.png`) });
    await agree.click();
    await expect(page.getByText('You agreed to the Terms of Service.')).toBeVisible();
  });
}

test('the Terms page sets the date and numbered sections in a reading column', async ({
  page,
}, info) => {
  await serve(page, []);
  await page.goto('/terms');
  const article = page.getByRole('article');
  await expect(article.getByRole('heading', { level: 2, name: 'Terms of Service' })).toBeVisible();
  await expect(article.getByText('Last updated: January 1, 2026.')).toBeVisible();
  await expect(article.getByRole('heading', { level: 3 })).toHaveCount(24);
  const width = (await article.boundingBox())!.width;
  expect(width).toBeLessThanOrEqual(760);
  await page.screenshot({ path: info.outputPath('terms-page-desktop.png'), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await fitsWidth(page)).toBe(true);
});
