// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as api from '@/lib/api/accounts';
import * as self from '@/lib/api/accountSelf';
import type { AccountIdentity, AuthOptions } from '@/lib/api/accounts';
import { announceProfileSaved } from '@/lib/api/profileEvents';
import { getUserProfile, type UserProfile } from '@/lib/api/userProfile';
import { AccountSecurity } from './AccountSecurity';

// The Account page's header names the account and shows its picture as the
// account menu does (#1681): the name saved in My settings, else the sign-up
// name, and the uploaded photo or the account's companion.

vi.mock('@/lib/api/accounts', () => ({ getAuthOptions: vi.fn() }));
vi.mock('@/lib/api/accountSelf', () => ({ getOwnAccount: vi.fn() }));
vi.mock('@/lib/api/userProfile', () => ({ getUserProfile: vi.fn() }));

const OPTIONS = { email_delivery: true, phone: { enabled: false } } as unknown as AuthOptions;
const ACCOUNT: AccountIdentity = {
  locale: null,
  email: 'jason@example.edu',
  email_verified: true,
  login_name: null,
  phone: null,
  has_password: true,
  identity_verified: true,
  user_name: 'Jason',
  label: 'jason@example.edu',
};
const PROFILE: UserProfile = {
  email: 'jason@example.edu',
  first_name: '',
  last_name: '',
  image_data_url: null,
  revision: 1,
  companion_data_url: 'data:image/svg+xml,<svg id="jason-companion"></svg>',
};
// Each test signs in as an account of its own: profiles are kept per account.
let account = 0;
const nextAccount = () => `account-${(account += 1)}`;

const header = async (name: string) =>
  (await screen.findByText(name, { selector: 'span' })).closest('div.flex') as HTMLElement;

beforeEach(() => {
  vi.mocked(api.getAuthOptions).mockResolvedValue(OPTIONS);
  vi.mocked(self.getOwnAccount).mockResolvedValue(ACCOUNT);
  vi.mocked(getUserProfile).mockResolvedValue(PROFILE);
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe('the Account page header', () => {
  it('shows the sign-up name with the account’s companion while no name is saved', async () => {
    render(<AccountSecurity userId={nextAccount()} />);
    const summary = await header('Jason');
    expect(await screen.findByRole('img', { hidden: true })).toHaveAttribute(
      'src',
      PROFILE.companion_data_url,
    );
    expect(summary).toHaveTextContent('jason@example.edu');
  });

  it('follows the name and photo saved in My settings, without a reload', async () => {
    vi.mocked(getUserProfile).mockResolvedValue({
      ...PROFILE,
      first_name: 'Jay',
      last_name: 'Smith',
      image_data_url: 'data:image/png;base64,AAAA',
    });
    render(<AccountSecurity userId={nextAccount()} />);
    await header('Jay Smith');
    expect(screen.queryByText('Jason')).not.toBeInTheDocument();
    expect(screen.getByRole('img', { hidden: true })).toHaveAttribute(
      'src',
      'data:image/png;base64,AAAA',
    );
    act(() => announceProfileSaved({ ...PROFILE, first_name: 'Jason', last_name: 'Lee' }));
    await header('Jason Lee');
  });

  it('keeps the sign-up name and its initial where the profile cannot be read', async () => {
    // Outside Settings, as on the page of an account still waiting for access.
    render(<AccountSecurity />);
    const summary = await header('Jason');
    expect(summary).toHaveTextContent(/^JJason/);
    expect(getUserProfile).not.toHaveBeenCalled();
  });
});
