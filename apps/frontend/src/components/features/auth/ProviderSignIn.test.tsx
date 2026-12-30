// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/accounts';
import type { AccountIdentity, AuthOptions } from '@/lib/api/accounts';
import * as self from '@/lib/api/accountSelf';
import { APIError } from '@/lib/utils/errors';
import { leaveFor } from '../agents/githubAccess';
import { providerSignInZhCN } from '@/lib/i18n/dictionaries/providerSignIn.zh-CN';
import { AccountSecurity } from './AccountSecurity';
import { LocalLogin } from './LocalLogin';
import { SignupPage } from './SignupPage';
import { takeProviderTrip } from './providerTrip';
import { accountIdentity, authOptions } from '@/test/accounts';
import { expectReady, expectWaiting, press } from '@/test/heldRequest';

const nav = vi.hoisted(() => ({ params: new URLSearchParams() }));
vi.mock('next/navigation', () => ({ useSearchParams: () => nav.params }));
vi.mock('@/lib/auth/sessionSync', () => ({ announceSession: vi.fn() }));
vi.mock('../agents/githubAccess', () => ({ leaveFor: vi.fn() }));
vi.mock('@/lib/api/accounts', () => ({
  getAuthOptions: vi.fn(),
  listBrowserAccounts: vi.fn(),
  loginAccount: vi.fn(),
  loginPhone: vi.fn(),
  sendPhoneCode: vi.fn(),
  signupAccount: vi.fn(),
  signupPhone: vi.fn(),
  startProviderSignIn: vi.fn(),
}));
vi.mock('@/lib/api/accountSelf', () => ({
  getOwnAccount: vi.fn(),
  changePassword: vi.fn(),
  requestEmailBind: vi.fn(),
  bindPhone: vi.fn(),
  deleteOwnAccount: vi.fn(),
  startProviderLink: vi.fn(),
  unlinkProvider: vi.fn(),
  getProviderModels: vi.fn(() => Promise.resolve('off')),
  openProviderAccount: vi.fn(),
  removePhone: vi.fn(),
}));

const PLAIN = authOptions({ sign_in_provider: null });
const PROVIDER = { name: 'Example Inference' };
const WITH_PROVIDER: AuthOptions = {
  ...PLAIN,
  sign_in_provider: PROVIDER,
  provider_signup_enabled: true,
};
const IDENTITY = accountIdentity({ provider_linked: false });
const CONTINUE = { name: 'Continue with Example Inference' };

function comesAfter(earlier: Element, later: Element): boolean {
  return Boolean(earlier.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING);
}

beforeEach(() => {
  vi.resetAllMocks();
  window.sessionStorage.clear();
  window.history.replaceState(null, '', '/');
  nav.params = new URLSearchParams();
  vi.mocked(api.listBrowserAccounts).mockReturnValue(new Promise(() => {}));
});
afterEach(cleanup);

describe('the sign-in page', () => {
  it('is there from the first paint when the sign-in settings name the provider', () => {
    // The options never arrive: the settings the page rendered with suffice,
    // so nothing under the form moves when they do (#1679).
    vi.mocked(api.getAuthOptions).mockReturnValue(new Promise(() => {}));
    render(<LocalLogin signupEnabled provider={PROVIDER} />);
    const button = screen.getByRole('button', CONTINUE);
    expect(comesAfter(screen.getByLabelText('Password'), button)).toBe(true);
    expect(
      screen.getByText(/By continuing with Example Inference, you agree to the/),
    ).toBeVisible();
  });

  it('leaves no space for a provider the sign-in settings say there is none of', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(PLAIN);
    render(<LocalLogin signupEnabled provider={null} />);
    expect(screen.queryByRole('button', { name: /Continue with/ })).toBeNull();
    expect(screen.queryByText(/By continuing with/)).toBeNull();
    await waitFor(() => expect(api.getAuthOptions).toHaveBeenCalled());
    expect(screen.queryByRole('button', { name: /Continue with/ })).toBeNull();
  });

  it('continues with the provider, accepting the Terms, and ends where sign-in would', async () => {
    nav.params = new URLSearchParams({ return_to: '/projects/1' });
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(api.startProviderSignIn).mockResolvedValue('https://provider.example/authorize?s=1');
    render(<LocalLogin signupEnabled provider={PROVIDER} />);
    const button = await screen.findByRole('button', CONTINUE);
    expect(
      screen.getByText(/By continuing with Example Inference, you agree to the/),
    ).toBeVisible();
    expect(screen.getByRole('link', { name: 'Terms of Service' })).toHaveAttribute(
      'href',
      '/terms',
    );
    const hint = screen.getByText(/link Example Inference on your Account page/);
    expect(hint).toBeVisible();
    expect(hint.textContent).not.toMatch(/\b(?:below|above)\b/i);
    expect(providerSignInZhCN['providerSignIn.existingHint']).not.toMatch(/下方|上方/);
    expect(comesAfter(screen.getByLabelText('Password'), button)).toBe(true);
    expect(comesAfter(screen.getByRole('link', { name: 'Create account' }), button)).toBe(true);
    expect(button).not.toHaveClass('ui-button');
    expect(button).toHaveClass('ui-link');
    expect(button).not.toHaveClass('text-muted');

    fireEvent.click(button);
    await waitFor(() =>
      expect(leaveFor).toHaveBeenCalledWith('https://provider.example/authorize?s=1'),
    );
    expect(api.startProviderSignIn).toHaveBeenCalledTimes(1);
    expect(takeProviderTrip()).toEqual({ kind: 'sign_in', returnTo: '/projects/1' });
  });

  it('keeps no return address that would leave this app', async () => {
    nav.params = new URLSearchParams({ return_to: '//evil.example/' });
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(api.startProviderSignIn).mockResolvedValue('https://provider.example/authorize');
    render(<LocalLogin signupEnabled provider={PROVIDER} />);
    fireEvent.click(await screen.findByRole('button', CONTINUE));
    await waitFor(() => expect(leaveFor).toHaveBeenCalled());
    expect(takeProviderTrip()).toEqual({ kind: 'sign_in', returnTo: '/' });
  });

  it('moves to the address the sign-in comes back to before leaving from another', async () => {
    // This page is served at an alias; the provider sends the browser back to the
    // web app URL, where this browser holds nothing of the trip.
    window.history.replaceState(null, '', '/login?return_to=%2F');
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(api.startProviderSignIn).mockResolvedValue(
      'https://provider.example/authorize?redirect_uri=https%3A%2F%2Fapp.example%2Fsign-in%2Fprovider',
    );
    render(<LocalLogin signupEnabled provider={PROVIDER} />);
    fireEvent.click(await screen.findByRole('button', CONTINUE));
    await waitFor(() =>
      expect(leaveFor).toHaveBeenCalledWith('https://app.example/login?return_to=%2F'),
    );
    expect(takeProviderTrip()).toBeNull();
  });

  it('stays, and says so, when the trip cannot start', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(api.startProviderSignIn).mockRejectedValue(new APIError('SERVER_ERROR', '', 500));
    render(<LocalLogin signupEnabled provider={PROVIDER} />);
    fireEvent.click(await screen.findByRole('button', CONTINUE));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not start signing in with Example Inference. Try again.',
    );
    expectReady(screen.getByRole('button', CONTINUE));
    expect(leaveFor).not.toHaveBeenCalled();
    expect(takeProviderTrip()).toBeNull();
  });

  it('waits until the page has gone, and works again when Back returns to it', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(api.startProviderSignIn).mockResolvedValue('https://provider.example/authorize');
    render(<LocalLogin signupEnabled provider={PROVIDER} />);
    press(await screen.findByRole('button', CONTINUE));
    await waitFor(() => expect(leaveFor).toHaveBeenCalledOnce());
    expectWaiting(
      screen.getByRole('button', { name: 'Opening Example Inference…' }),
      api.startProviderSignIn,
    );

    await act(async () => window.dispatchEvent(new Event('pageshow')));
    expectReady(screen.getByRole('button', CONTINUE));
  });
});

describe('the sign-up page', () => {
  it('offers the provider quietly, under the form', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(api.startProviderSignIn).mockResolvedValue('https://provider.example/authorize');
    render(<SignupPage />);
    const button = await screen.findByRole('button', CONTINUE);
    expect(comesAfter(screen.getByLabelText('Email'), button)).toBe(true);
    expect(comesAfter(screen.getByRole('link', { name: 'Sign in' }), button)).toBe(true);
    expect(button).not.toHaveClass('ui-button');
    expect(button).toHaveClass('ui-link');
    expect(button).not.toHaveClass('text-muted');
    expect(
      screen.getByText(/By continuing with Example Inference, you agree to the/),
    ).toBeVisible();
    fireEvent.click(button);
    await waitFor(() =>
      expect(leaveFor).toHaveBeenCalledWith('https://provider.example/authorize'),
    );
    expect(takeProviderTrip()).toEqual({ kind: 'sign_in', returnTo: '/' });
    expect(screen.queryByText(/from your Account page/)).toBeNull();
  });

  it('offers no provider when the deployment names none', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(PLAIN);
    render(<SignupPage />);
    expect(await screen.findByLabelText('Email')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Continue with/ })).toBeNull();
  });

  it('offers the provider alone where email and phone sign-up cannot run', async () => {
    // Verification on and no mail: email sign-up is closed, continuing mails nothing.
    vi.mocked(api.getAuthOptions).mockResolvedValue({
      ...WITH_PROVIDER,
      signup_enabled: false,
      email_delivery: false,
    });
    vi.mocked(api.startProviderSignIn).mockResolvedValue('https://provider.example/authorize');
    render(<SignupPage />);
    const button = await screen.findByRole('button', CONTINUE);
    expect(button).toHaveClass('ui-button');
    fireEvent.click(button);
    await waitFor(() =>
      expect(leaveFor).toHaveBeenCalledWith('https://provider.example/authorize'),
    );
    expect(screen.getByRole('heading', { name: 'Create account' })).toBeInTheDocument();
    expect(screen.queryByLabelText('Email')).toBeNull();
    expect(screen.queryByText('or')).toBeNull();
    expect(screen.queryByText(/does not currently offer/)).toBeNull();
  });

  it('is closed when continuing could not make an account either', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue({
      ...WITH_PROVIDER,
      signup_enabled: false,
      provider_signup_enabled: false,
    });
    render(<SignupPage />);
    expect(
      await screen.findByText(
        'This deployment does not currently offer local account registration.',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Continue with/ })).toBeNull();
  });
});

describe('the provider on the Account page', () => {
  const open = async (name: string) => fireEvent.click(await screen.findByRole('button', { name }));

  it('has no row when the deployment names no provider', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(PLAIN);
    vi.mocked(self.getOwnAccount).mockResolvedValue(IDENTITY);
    render(<AccountSecurity />);
    expect(await screen.findByText('me@example.edu', { selector: 'span' })).toBeVisible();
    await waitFor(() => expect(api.getAuthOptions).toHaveBeenCalled());
    expect(screen.queryByText('Example Inference')).toBeNull();
    expect(screen.queryByText('Not linked')).toBeNull();
  });

  it('links once the owner proves it, going to the provider and coming back here', async () => {
    window.history.replaceState(null, '', '/settings/account');
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(self.getOwnAccount).mockResolvedValue(IDENTITY);
    vi.mocked(self.startProviderLink).mockResolvedValue('https://provider.example/authorize?s=2');
    render(<AccountSecurity />);
    expect(await screen.findByText('Not linked')).toBeVisible();
    await open('Link an account at Example Inference');
    const form = screen.getByRole('group', { name: 'Link an account at Example Inference' });
    expect(form).toHaveTextContent(
      'Confirm it is you, then sign in at Example Inference with the account to link.',
    );
    expect(within(form).getByLabelText('Current password')).toHaveFocus();
    fireEvent.change(within(form).getByLabelText('Current password'), {
      target: { value: 'Oldpass123' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Continue to Example Inference' }));
    await waitFor(() =>
      expect(leaveFor).toHaveBeenCalledWith('https://provider.example/authorize?s=2'),
    );
    expect(self.startProviderLink).toHaveBeenCalledWith({ password: 'Oldpass123' });
    expect(takeProviderTrip()).toEqual({ kind: 'link', returnTo: '/settings/account' });
  });

  it('moves to the address a link comes back to before leaving from another', async () => {
    window.history.replaceState(null, '', '/settings/account');
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(self.getOwnAccount).mockResolvedValue(IDENTITY);
    vi.mocked(self.startProviderLink).mockResolvedValue(
      'https://provider.example/authorize?redirect_uri=https%3A%2F%2Fapp.example%2Fsign-in%2Fprovider',
    );
    render(<AccountSecurity />);
    await open('Link an account at Example Inference');
    const form = screen.getByRole('group', { name: 'Link an account at Example Inference' });
    fireEvent.change(within(form).getByLabelText('Current password'), {
      target: { value: 'Oldpass123' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Continue to Example Inference' }));
    await waitFor(() =>
      expect(leaveFor).toHaveBeenCalledWith('https://app.example/settings/account'),
    );
    expect(takeProviderTrip()).toBeNull();
  });

  it('links an account without a password by a code sent to its phone', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(self.getOwnAccount).mockResolvedValue({
      ...IDENTITY,
      email: null,
      has_password: false,
      phone: '+8613800000000',
      label: '+8613800000000',
    });
    vi.mocked(api.sendPhoneCode).mockResolvedValue({ ok: true, retry_after: 60 });
    vi.mocked(self.startProviderLink).mockResolvedValue('https://provider.example/authorize?s=3');
    render(<AccountSecurity />);
    await open('Link an account at Example Inference');
    const form = screen.getByRole('group', { name: 'Link an account at Example Inference' });
    expect(within(form).queryByLabelText('Current password')).toBeNull();
    fireEvent.click(within(form).getByRole('button', { name: 'Send code' }));
    await waitFor(() =>
      expect(api.sendPhoneCode).toHaveBeenCalledWith('+8613800000000', 'link_provider', undefined),
    );
    fireEvent.change(within(form).getByLabelText('Verification code'), {
      target: { value: '123456' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Continue to Example Inference' }));
    await waitFor(() =>
      expect(leaveFor).toHaveBeenCalledWith('https://provider.example/authorize?s=3'),
    );
    expect(self.startProviderLink).toHaveBeenCalledWith({ phone_code: '123456' });
  });

  it.each([
    [
      'provider_already_linked',
      409,
      'Already linked.',
      'This account is already linked to an account at the sign-in provider.',
    ],
    ['wrong_password', 400, 'Wrong password.', 'Wrong password.'],
  ])('says why a link cannot start: %s', async (code, status, words, shown) => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(self.getOwnAccount).mockResolvedValue(IDENTITY);
    vi.mocked(self.startProviderLink).mockRejectedValue(new APIError(code, words, status));
    render(<AccountSecurity />);
    await open('Link an account at Example Inference');
    fireEvent.change(screen.getByLabelText('Current password'), {
      target: { value: 'Oldpass123' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Continue to Example Inference' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(shown);
    expect(leaveFor).not.toHaveBeenCalled();
    expect(takeProviderTrip()).toBeNull();
  });

  it('unlinks once the owner proves it, and shows the account as it is now', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(self.getOwnAccount)
      .mockResolvedValueOnce({ ...IDENTITY, provider_linked: true })
      .mockResolvedValue(IDENTITY);
    vi.mocked(self.unlinkProvider).mockResolvedValue(IDENTITY);
    render(<AccountSecurity />);
    expect(await screen.findByText('Linked')).toBeVisible();
    await open('Unlink Example Inference');
    expect(
      screen.getByText(/will no longer sign in to this account, and its other sessions/),
    ).toBeVisible();
    // A session alone does not take a way in away: the form asks for the password.
    fireEvent.change(screen.getByLabelText('Current password'), {
      target: { value: 'Oldpass123' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Unlink' }));
    expect(
      await screen.findByText(
        'Example Inference is unlinked. This account’s other sessions were signed out.',
      ),
    ).toBeVisible();
    expect(self.unlinkProvider).toHaveBeenCalledWith({ password: 'Oldpass123' });
    expect(await screen.findByText('Not linked')).toBeVisible();
    expect(self.getOwnAccount).toHaveBeenCalledTimes(2);
  });

  it('unlinks an account without a password by a code sent to its phone', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(self.getOwnAccount).mockResolvedValue({
      ...IDENTITY,
      email: null,
      has_password: false,
      phone: '+8613800000000',
      provider_linked: true,
      label: '+8613800000000',
    });
    vi.mocked(api.sendPhoneCode).mockResolvedValue({ ok: true, retry_after: 60 });
    vi.mocked(self.unlinkProvider).mockResolvedValue({ ...IDENTITY, provider_linked: false });
    render(<AccountSecurity />);
    await open('Unlink Example Inference');
    const form = screen.getByRole('group', { name: 'Unlink Example Inference' });
    expect(within(form).queryByLabelText('Current password')).toBeNull();
    fireEvent.click(within(form).getByRole('button', { name: 'Send code' }));
    await waitFor(() =>
      expect(api.sendPhoneCode).toHaveBeenCalledWith(
        '+8613800000000',
        'unlink_provider',
        undefined,
      ),
    );
    fireEvent.change(within(form).getByLabelText('Verification code'), {
      target: { value: '123456' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Unlink' }));
    await waitFor(() => expect(self.unlinkProvider).toHaveBeenCalledWith({ phone_code: '123456' }));
  });

  it('keeps the only way to sign in, saying why', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(self.getOwnAccount).mockResolvedValue({
      ...IDENTITY,
      email: null,
      has_password: false,
      provider_linked: true,
    });
    vi.mocked(self.unlinkProvider).mockRejectedValue(
      new APIError('last_sign_in_method', 'Last way in.', 409),
    );
    render(<AccountSecurity />);
    await open('Unlink Example Inference');
    fireEvent.click(screen.getByRole('button', { name: 'Unlink' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Add an email address and a password first, or a phone number where phone sign-in is offered',
    );
    expectReady(screen.getByRole('button', { name: 'Unlink' }));
  });

  it.each([
    ['Unlink Example Inference', 'Unlink', 'unlinkProvider'],
    ['Remove phone number', 'Remove phone number', 'removePhone'],
  ] as const)('says why an account not accepted cannot %s', async (row, button, call) => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(self.getOwnAccount).mockResolvedValue({
      ...IDENTITY,
      phone: '+8613800000000',
      provider_linked: true,
    });
    vi.mocked(self[call]).mockRejectedValue(
      new APIError('sign_in_method_kept', 'Server words.', 409),
    );
    render(<AccountSecurity />);
    await open(row);
    fireEvent.change(screen.getByLabelText('Current password'), {
      target: { value: 'Oldpass123' },
    });
    fireEvent.click(screen.getByRole('button', { name: button }));
    expect(await screen.findByRole('alert')).toHaveTextContent('turned down or withdrawn');
  });

  it('opens the account the models use once the owner proves it', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(self.getOwnAccount).mockResolvedValue({ ...IDENTITY, provider_linked: true });
    vi.mocked(self.getProviderModels).mockResolvedValueOnce('given');
    vi.mocked(self.openProviderAccount).mockResolvedValue('https://provider.example/open?token=1');
    render(<AccountSecurity />);
    await open('Open your Example Inference account');
    expect(screen.getByText('Use the linked account')).toBeVisible();
    fireEvent.change(screen.getByLabelText('Current password'), {
      target: { value: 'Oldpass123' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Continue to Example Inference' }));
    await waitFor(() =>
      expect(leaveFor).toHaveBeenCalledWith('https://provider.example/open?token=1'),
    );
    expect(self.openProviderAccount).toHaveBeenCalledWith({ password: 'Oldpass123' });
  });

  it('asks for the models of an account that was linked without them', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(self.getOwnAccount).mockResolvedValue({ ...IDENTITY, provider_linked: true });
    vi.mocked(self.getProviderModels).mockResolvedValueOnce('needed');
    vi.mocked(self.startProviderLink).mockResolvedValue('https://provider.example/authorize?s=4');
    render(<AccountSecurity />);
    await open('Allow models from Example Inference');
    expect(screen.getByText(/allow it to run your models here/)).toBeVisible();
    fireEvent.change(screen.getByLabelText('Current password'), {
      target: { value: 'Oldpass123' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Continue to Example Inference' }));
    await waitFor(() =>
      expect(leaveFor).toHaveBeenCalledWith('https://provider.example/authorize?s=4'),
    );
  });

  it('says once that a link was just made, and takes that out of the address', async () => {
    window.history.replaceState(null, '', '/account?provider=linked');
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(self.getOwnAccount).mockResolvedValue({ ...IDENTITY, provider_linked: true });
    render(<AccountSecurity />);
    expect(
      await screen.findByText(
        'Example Inference is linked. You can now continue with Example Inference to sign in.',
      ),
    ).toBeVisible();
    expect(window.location.pathname).toBe('/account');
    expect(window.location.search).toBe('');
  });

  it('claims no link the account does not have', async () => {
    window.history.replaceState(null, '', '/account?provider=linked');
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(self.getOwnAccount).mockResolvedValue(IDENTITY);
    render(<AccountSecurity />);
    expect(await screen.findByText('Not linked')).toBeVisible();
    expect(screen.queryByText(/is linked/)).toBeNull();
    expect(window.location.search).toBe('');
  });
});

describe('an account that signs in only with its provider', () => {
  const PROVIDER_ONLY: AccountIdentity = {
    ...IDENTITY,
    email: null,
    email_verified: false,
    has_password: false,
    phone: null,
    provider_linked: true,
    label: 'Example Inference account',
  };
  const WITH_EMAIL = { ...PROVIDER_ONLY, email: 'me@example.edu', email_verified: true };
  const open = async (name: string) => fireEvent.click(await screen.findByRole('button', { name }));
  const fill = (label: string, value: string) =>
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  beforeEach(() => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(WITH_PROVIDER);
    vi.mocked(self.getOwnAccount).mockResolvedValue(PROVIDER_ONLY);
  });

  it.each([
    ['the provider', {}],
    ['the provider and a phone number', { phone: '+8613800138000' }],
    ['a phone number', { phone: '+8613800138000', provider_linked: false }],
  ])('asks for an email before a password when signing in with %s', async (_how, ways) => {
    vi.mocked(self.getOwnAccount).mockResolvedValue({ ...PROVIDER_ONLY, ...ways });
    render(<AccountSecurity />);
    expect(await screen.findByText('Add an email first.')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Set a password' })).toBeNull();
  });

  it('asks for no email where the deployment cannot send mail', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue({
      ...WITH_PROVIDER,
      email_delivery: false,
      phone: { enabled: true, default_country_code: '86' },
    });
    render(<AccountSecurity />);
    expect(await screen.findByRole('button', { name: 'Add phone number' })).toBeVisible();
    expect(screen.queryByText('Add an email first.')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Set a password' })).toBeNull();
  });

  it.each([{ email: 'me@example.edu', email_verified: true }, { login_name: 'me' }])(
    'may set one with %j',
    async (identifier) => {
      vi.mocked(self.getOwnAccount).mockResolvedValue({ ...PROVIDER_ONLY, ...identifier });
      render(<AccountSecurity />);
      expect(await screen.findByRole('button', { name: 'Set a password' })).toBeVisible();
      expect(screen.queryByText('Add an email first.')).toBeNull();
    },
  );

  it('sets a first password without being asked for one it does not have', async () => {
    vi.mocked(self.getOwnAccount).mockResolvedValue(WITH_EMAIL);
    vi.mocked(self.changePassword).mockResolvedValue({ ok: true });
    render(<AccountSecurity />);
    await open('Set a password');
    expect(screen.queryByLabelText('Current password')).toBeNull();
    expect(screen.queryByLabelText('Verification code')).toBeNull();
    fill('Password', 'Newpass123');
    fill('Confirm password', 'Newpass123');
    fireEvent.click(screen.getByRole('button', { name: 'Save password' }));
    await waitFor(() =>
      expect(self.changePassword).toHaveBeenCalledWith({
        old_password: undefined,
        phone_code: undefined,
        new_password: 'Newpass123',
      }),
    );
  });

  it('offers to sign in again with the provider when its last sign-in is too old', async () => {
    window.history.replaceState(null, '', '/settings/account');
    vi.mocked(self.requestEmailBind).mockRejectedValue(
      new APIError(
        'proof_required',
        'Sign out, sign in again with the service this account is linked to, and try again within ten minutes.',
        400,
      ),
    );
    vi.mocked(api.startProviderSignIn).mockResolvedValue('https://provider.example/authorize?s=4');
    render(<AccountSecurity />);
    await open('Add email');
    expect(screen.queryByLabelText('Current password')).toBeNull();
    fill('New email address', 'me@example.edu');
    fireEvent.click(screen.getByRole('button', { name: 'Send confirmation link' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('try again within ten minutes');
    expect(self.requestEmailBind).toHaveBeenCalledWith('me@example.edu', {});
    fireEvent.click(screen.getByRole('button', { name: 'Sign in again with Example Inference' }));
    await waitFor(() =>
      expect(leaveFor).toHaveBeenCalledWith('https://provider.example/authorize?s=4'),
    );
    expect(takeProviderTrip()).toEqual({ kind: 'again', returnTo: '/settings/account' });
  });

  it('deletes itself without proof fields, and offers the way past a stale sign-in', async () => {
    vi.mocked(self.deleteOwnAccount).mockRejectedValue(
      new APIError('proof_required', 'Sign in again first.', 400),
    );
    render(<AccountSecurity />);
    await open('Delete account');
    expect(screen.queryByLabelText('Current password')).toBeNull();
    fill('Type Example Inference account to confirm', 'Example Inference account');
    fireEvent.click(screen.getByRole('button', { name: 'Delete my account' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Sign in again first.');
    expect(self.deleteOwnAccount).toHaveBeenCalledWith('Example Inference account', {});
    expect(
      screen.getByRole('button', { name: 'Sign in again with Example Inference' }),
    ).toBeVisible();
  });

  it('offers no way to sign in again for any other refusal', async () => {
    vi.mocked(self.getOwnAccount).mockResolvedValue(WITH_EMAIL);
    vi.mocked(self.changePassword).mockRejectedValue(
      new APIError('rate_limited', 'Too many attempts.', 429),
    );
    render(<AccountSecurity />);
    await open('Set a password');
    fill('Password', 'Newpass123');
    fill('Confirm password', 'Newpass123');
    fireEvent.click(screen.getByRole('button', { name: 'Save password' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Too many attempts.');
    expect(screen.queryByRole('button', { name: /Sign in again/ })).toBeNull();
  });

  it('drops the way to sign in again once the form finds another problem itself', async () => {
    vi.mocked(self.getOwnAccount).mockResolvedValue(WITH_EMAIL);
    vi.mocked(self.changePassword).mockRejectedValue(
      new APIError('proof_required', 'Sign in again first.', 400),
    );
    render(<AccountSecurity />);
    await open('Set a password');
    fill('Password', 'Newpass123');
    fill('Confirm password', 'Newpass123');
    fireEvent.click(screen.getByRole('button', { name: 'Save password' }));
    expect(
      await screen.findByRole('button', { name: 'Sign in again with Example Inference' }),
    ).toBeVisible();
    fill('Confirm password', 'Different123');
    fireEvent.click(screen.getByRole('button', { name: 'Save password' }));
    expect(await screen.findByText('Passwords do not match.')).toBeVisible();
    expect(screen.queryByRole('button', { name: /Sign in again/ })).toBeNull();
    expect(self.changePassword).toHaveBeenCalledTimes(1);
  });
});
