import { type Page } from '@playwright/test';
import { heldAdministrator, readsOf } from './adminPages';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';

// The domains whose people need no approval had a page of their own under Users. They are a setting
// beside the approval policy that reads them.

const NAME = 'Domains that need no approval';
const EMPTY = 'This list is empty, so every verified account is approved automatically.';

async function administrator(page: Page, states: ConstructorParameters<typeof SettingsServer>[0]) {
  const { answer } = await heldAdministrator(page, 'few');
  for (const read of [...readsOf('/admin/settings'), ...readsOf('/admin/users')])
    await answer(read);
  const server = new SettingsServer(states);
  await server.route(page);
  return server;
}

const LISTED = {
  'application/accounts.approval_policy': { value: 'domains' },
  'application/accounts.signup_domains': { value: 'lab.edu, *.lab.edu' },
};
const box = (page: Page) => page.getByRole('textbox', { name: NAME });
const entries = (page: Page) => page.getByRole('list', { name: NAME }).getByRole('listitem');

test.afterEach(noUnknownCalls);

test('the old address and the button on Users lead to the list', async ({ page }) => {
  await administrator(page, LISTED);
  await page.goto('/admin/users/policy');
  await expect(page).toHaveURL(/\/admin\/settings\/sign-in#accounts\.signup_domains$/);
  await expect(box(page)).toBeInViewport();
  await expect(box(page)).toBeFocused();
  await expect(entries(page)).toHaveText([/lab\.edu/, /\*\.lab\.edu/]);

  await page.goto('/admin/users');
  await page.getByRole('link', { name: 'Sign-up rules' }).click();
  await expect(page).toHaveURL(/\/admin\/settings\/sign-in$/);
  await expect(page.getByRole('combobox', { name: 'Approval' })).toBeInViewport();
});

test('the old address leads to the policy while it does not read the list', async ({ page }) => {
  await administrator(page, {});
  await page.goto('/admin/users/policy#signup-domains');
  await expect(page.getByRole('combobox', { name: 'Approval' })).toBeFocused();
  await expect(box(page)).toHaveCount(0);
});

test('a policy and its domains are listed, corrected, reviewed and saved together', async ({
  page,
}) => {
  const server = await administrator(page, {});
  await page.goto('/admin/settings/sign-in');
  await page.getByRole('combobox', { name: 'Approval' }).click();
  await page.getByRole('option', { name: 'Listed domains need none' }).click();
  await expect(page.getByText(EMPTY)).toBeVisible();

  await box(page).fill('lab.edu, *.lab.edu other.edu');
  await page.keyboard.press('Enter');
  await expect(entries(page)).toHaveCount(3);
  await expect(page.getByText(EMPTY)).toHaveCount(0);
  await box(page).fill('@cs.edu');
  await page.keyboard.press('Enter');
  await expect(box(page)).toHaveAccessibleDescription(/“@cs\.edu” is not a domain\./);
  // The last entry goes with Backspace, any with its button.
  await page.keyboard.press('Backspace');
  await expect(box(page)).not.toHaveAccessibleDescription(/is not a domain/);
  await page.getByRole('button', { name: 'Remove other.edu' }).click();
  await expect(entries(page)).toHaveCount(2);

  const bar = page.getByRole('region', { name: 'Unsaved changes' });
  await bar.getByRole('button', { name: 'Review' }).click();
  const review = page.getByRole('dialog', { name: 'Review 2 changes' });
  await expect(review).toContainText('People at the listed domains get access at once.');
  await review.getByRole('button', { name: 'Save' }).click();
  await expect(review).toBeHidden();
  expect(server.saved).toEqual([
    { 'accounts.approval_policy': 'domains', 'accounts.signup_domains': 'lab.edu,*.lab.edu' },
  ]);
});
