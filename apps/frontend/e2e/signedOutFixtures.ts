// What the pages before sign-in read, for a browser without a session.
import type { Page } from '@playwright/test';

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

/** `options` are the deployment's sign-in options that differ from the usual ones. */
export async function routeSignedOut(page: Page, options: object = {}) {
  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({ status: 401, json: { detail: 'Not signed in' } }),
  );
  await page.route('**/api/v1/auth/config', (route) =>
    route.fulfill({ json: { signup_enabled: true } }),
  );
  await page.route('**/api/v1/auth/options', (route) =>
    route.fulfill({ json: { ...OPTIONS, ...options } }),
  );
}
