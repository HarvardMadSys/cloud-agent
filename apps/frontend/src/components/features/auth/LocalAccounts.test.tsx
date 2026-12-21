// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as api from '@/lib/api/accounts';
import { APIError } from '@/lib/utils/errors';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { SiteConfigProvider } from '@/components/providers/SiteConfigProvider';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { MailTokenForm } from './MailTokenForm';
import { EmailRequestForm } from './EmailRequestForm';
import { LocalLogin } from './LocalLogin';

vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams() }));
vi.mock('@/lib/api/accounts', () => ({
  signupAccount: vi.fn(),
  loginAccount: vi.fn(),
  getAuthConfig: vi.fn(),
  getAuthOptions: vi.fn(),
  verifyAccountEmail: vi.fn(),
  verifyAccountEmailCode: vi.fn(),
  resetPassword: vi.fn(),
  forgotPassword: vi.fn(),
  resendVerification: vi.fn(),
}));
vi.mock('@/lib/auth/sessionSync', () => ({ announceSession: vi.fn() }));
/** A deployment whose verification mail shows its code. */
const CODE_OPTIONS: api.AuthOptions = {
  signup_enabled: true,
  phone_signup_enabled: false,
  email_delivery: true,
  email_code: true,
  require_email_verification: true,
  phone: { enabled: false, default_country_code: '', allowed_prefixes: [] },
  turnstile_site_key: '',
  terms_url: '',
  terms_text: '',
  setup_required: false,
  max_accounts_per_browser: 5,
};
function fill(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}
beforeEach(() => {
  vi.resetAllMocks();
  window.history.replaceState(null, '', '/');
});
afterEach(cleanup);

describe('independent account forms', () => {
  it('verification consumes a fragment only after an explicit action and clears it from the address', async () => {
    vi.mocked(api.verifyAccountEmail).mockResolvedValue({ ok: true });
    window.history.replaceState(null, '', '/verify-email#token=mail-secret');
    render(<MailTokenForm purpose="verify" />);
    await waitFor(() => expect(window.location.hash).toBe(''));
    expect(api.verifyAccountEmail).not.toHaveBeenCalled();
    expect(document.body.textContent).not.toContain('mail-secret');
    fireEvent.click(screen.getByRole('button', { name: 'Verify email' }));
    await screen.findByText('Email verified. Sign in to apply for Cloud Agent access.');
    expect(api.verifyAccountEmail).toHaveBeenCalledWith('mail-secret');
  });
  it('a verified link names the application the deployment configured', async () => {
    vi.mocked(api.verifyAccountEmail).mockResolvedValue({ ok: true });
    window.history.replaceState(null, '', '/verify-email#token=mail-secret');
    render(
      <SiteConfigProvider
        config={{ branding: { ...NEUTRAL_SITE_CONFIG.branding, appName: 'Free Agent' } }}
      >
        <MailTokenForm purpose="verify" />
      </SiteConfigProvider>,
    );
    await waitFor(() => expect(window.location.hash).toBe(''));
    fireEvent.click(screen.getByRole('button', { name: 'Verify email' }));
    await screen.findByText('Email verified. Sign in to apply for Free Agent access.');
  });
  it('expired tokens offer recovery without pretending verification succeeded', async () => {
    vi.mocked(api.verifyAccountEmail).mockRejectedValue(
      new APIError('invalid_token', 'This link has expired.', 400),
    );
    window.history.replaceState(null, '', '/verify-email#token=old');
    render(<MailTokenForm purpose="verify" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Verify email' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('expired');
    expect(screen.getByRole('link', { name: 'Request a new link' })).toHaveAttribute(
      'href',
      '/resend-verification',
    );
  });
  it('asks for the password when the link was opened away from the signing-up browser', async () => {
    vi.mocked(api.verifyAccountEmail)
      .mockRejectedValueOnce(
        new APIError('verification_needs_password', 'Enter the password of the account.', 403),
      )
      .mockResolvedValueOnce({ ok: true });
    window.history.replaceState(null, '', '/verify-email#token=mail-secret');
    render(<MailTokenForm purpose="verify" />);
    expect(screen.queryByLabelText('Password')).not.toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: 'Verify email' }));
    const asked = await screen.findByRole('alert');
    expect(asked).toHaveTextContent('Enter the password you chose for this account');
    expect(asked).toHaveTextContent('open the link in the email in the browser you signed up');
    expect(asked).toHaveTextContent('the reset link works in any browser');
    expect(api.verifyAccountEmail).toHaveBeenCalledWith('mail-secret');
    expect(screen.getByRole('link', { name: 'Forgot password?' })).toHaveAttribute(
      'href',
      '/forgot-password',
    );
    fill('Password', 'Goodpass123');
    fireEvent.click(screen.getByRole('button', { name: 'Verify email' }));
    await screen.findByText('Email verified. Sign in to apply for Cloud Agent access.');
    expect(api.verifyAccountEmail).toHaveBeenLastCalledWith('mail-secret', 'Goodpass123');
    expect(api.verifyAccountEmail).toHaveBeenCalledTimes(2);
  });
  it('keeps the password field and says so when the password is wrong', async () => {
    vi.mocked(api.verifyAccountEmail)
      .mockRejectedValueOnce(new APIError('verification_needs_password', 'Enter it.', 403))
      .mockRejectedValueOnce(
        new APIError('wrong_password', 'That is not the password of the account.', 400),
      );
    window.history.replaceState(null, '', '/verify-email#token=mail-secret');
    render(<MailTokenForm purpose="verify" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Verify email' }));
    await screen.findByLabelText('Password');
    fill('Password', 'Wrongpass123');
    fireEvent.click(screen.getByRole('button', { name: 'Verify email' }));
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('not the password of the account'),
    );
    expect(screen.getByLabelText('Password')).toHaveValue('Wrongpass123');
    expect(screen.queryByText(/Email verified/)).not.toBeInTheDocument();
  });
  it('does not accept a token from a query parameter or storage', () => {
    window.history.replaceState(null, '', '/verify-email?token=unsafe-query');
    render(<MailTokenForm purpose="verify" />);
    expect(screen.getByRole('alert')).toHaveTextContent('incomplete');
    expect(screen.queryByRole('button', { name: 'Verify email' })).toBeNull();
    expect(api.verifyAccountEmail).not.toHaveBeenCalled();
  });
  it('takes the code from the mail when the verify page was opened without its link', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(CODE_OPTIONS);
    vi.mocked(api.verifyAccountEmailCode)
      .mockRejectedValueOnce(new APIError('invalid_code', 'That code is not valid.', 400))
      .mockRejectedValueOnce(new APIError('verification_needs_password', 'Enter it.', 403))
      .mockResolvedValueOnce({ ok: true });
    window.history.replaceState(null, '', '/verify-email');
    render(<MailTokenForm purpose="verify" />);
    expect(
      await screen.findByText(
        'This link is incomplete. Enter the code from the email instead, or request a new email.',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText('Password')).not.toBeInTheDocument();
    fill('Email', ' ada@example.edu ');
    fill('Code from the email', '654 321');
    expect(screen.getByLabelText('Code from the email')).toHaveValue('654321');
    fireEvent.click(screen.getByRole('button', { name: 'Verify email' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'That code is not valid. Enter the code from the latest verification email',
    );
    expect(screen.queryByLabelText('Password')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Verify email' }));
    await screen.findByLabelText('Password');
    expect(screen.getByRole('alert')).toHaveTextContent(
      'enter the code in the browser you signed up or signed in with',
    );
    expect(screen.getByRole('link', { name: 'Forgot password?' })).toHaveAttribute(
      'href',
      '/forgot-password',
    );
    fill('Password', 'Goodpass123');
    fireEvent.click(screen.getByRole('button', { name: 'Verify email' }));
    await screen.findByText('Email verified. Sign in to apply for Cloud Agent access.');
    expect(api.verifyAccountEmailCode).toHaveBeenNthCalledWith(1, 'ada@example.edu', '654321');
    expect(api.verifyAccountEmailCode).toHaveBeenLastCalledWith(
      'ada@example.edu',
      '654321',
      'Goodpass123',
    );
    expect(api.verifyAccountEmail).not.toHaveBeenCalled();
  });
  it('sends the owner to the link when no code may verify the address', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(CODE_OPTIONS);
    vi.mocked(api.verifyAccountEmailCode).mockRejectedValueOnce(
      new APIError('email_link_required', 'A code cannot verify this address.', 403),
    );
    window.history.replaceState(null, '', '/verify-email');
    render(<MailTokenForm purpose="verify" />);
    await screen.findByLabelText('Code from the email');
    fill('Email', 'boss@example.edu');
    fill('Code from the email', '123456');
    fireEvent.click(screen.getByRole('button', { name: 'Verify email' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'A code cannot verify this address. Open the link in the latest verification email',
    );
    expect(screen.queryByLabelText('Password')).not.toBeInTheDocument();
  });
  it('keeps the incomplete-link notice where the mail shows no code', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue({ ...CODE_OPTIONS, email_code: false });
    window.history.replaceState(null, '', '/verify-email');
    render(<MailTokenForm purpose="verify" />);
    await waitFor(() => expect(api.getAuthOptions).toHaveBeenCalled());
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Request a new email and open its link',
    );
    expect(screen.queryByLabelText('Code from the email')).not.toBeInTheDocument();
  });
  it('resets the password without retaining the token or password in browser storage, and tells the holder what a reclaiming reset cleared and to apply again (review T2)', async () => {
    vi.mocked(api.resetPassword).mockResolvedValue({ ok: true, reclaimed: true });
    window.history.replaceState(null, '', '/reset-password#token=reset-secret');
    render(<MailTokenForm purpose="reset" />);
    fill('Password', 'Goodpass123');
    fill('Confirm password', 'Goodpass123');
    fireEvent.submit(screen.getByRole('button', { name: 'Reset password' }).closest('form')!);
    await screen.findByText(/Password updated/);
    expect(api.resetPassword).toHaveBeenCalledWith('reset-secret', 'Goodpass123');
    expect(window.location.href).not.toContain('reset-secret');
    const stored = JSON.stringify({ ...localStorage, ...sessionStorage });
    expect(stored).not.toContain('reset-secret');
    expect(stored).not.toContain('Goodpass123');
    expect(screen.getByText(/apply again from the waiting list/)).toBeInTheDocument();
  });
  it('recovery gives the same generic response without enumerating accounts', async () => {
    vi.mocked(api.forgotPassword).mockResolvedValue({ ok: true });
    render(<EmailRequestForm purpose="reset" />);
    fill('Email', 'unknown@example.test');
    fireEvent.submit(screen.getByRole('button', { name: 'Send email' }).closest('form')!);
    expect(await screen.findByRole('status')).toHaveTextContent('If this account is eligible');
  });
  it.each(['reset', 'verify'] as const)(
    'says mail is unavailable instead of offering a %s form that can only fail',
    async (purpose) => {
      vi.mocked(api.getAuthOptions).mockResolvedValue({
        email_delivery: false,
      } as api.AuthOptions);
      render(<EmailRequestForm purpose={purpose} />);
      expect(await screen.findByRole('status')).toHaveTextContent('cannot send email');
      expect(screen.queryByRole('button', { name: 'Send email' })).toBeNull();
      expect(screen.getByRole('link', { name: 'Back to sign in' })).toBeInTheDocument();
    },
  );
  it('offers verification only for a typed unverified response', async () => {
    vi.mocked(api.loginAccount).mockRejectedValue(
      new APIError('email_not_verified', 'Verify your email.', 403),
    );
    render(<LocalLogin signupEnabled />);
    fill('Email or username', 'user@example.test');
    fill('Password', 'Goodpass123');
    fireEvent.submit(screen.getByRole('button', { name: 'Sign in' }).closest('form')!);
    await screen.findByRole('alert');
    expect(screen.getByRole('link', { name: 'Resend verification email' })).toHaveAttribute(
      'href',
      '/resend-verification',
    );
    expect(screen.queryByText(/identity provider/)).toBeNull();
    expect(screen.queryByLabelText('Code from the email')).not.toBeInTheDocument();
  });
  it('takes the code from the mail where a sign-in was refused for the unverified address', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue(CODE_OPTIONS);
    vi.mocked(api.loginAccount).mockRejectedValue(
      new APIError('email_not_verified', 'Verify your email.', 403),
    );
    vi.mocked(api.verifyAccountEmailCode).mockResolvedValue({ ok: true });
    render(<LocalLogin signupEnabled />);
    await waitFor(() => expect(api.getAuthOptions).toHaveBeenCalled());
    fill('Email or username', ' user@example.test ');
    fill('Password', 'Goodpass123');
    fireEvent.submit(screen.getByRole('button', { name: 'Sign in' }).closest('form')!);
    expect(
      await screen.findByText(
        'Enter the 6-digit code from the verification email here, or open its link.',
      ),
    ).toBeInTheDocument();
    fill('Code from the email', '123456');
    fireEvent.click(screen.getByRole('button', { name: 'Verify email' }));
    await screen.findByText('Email verified. Sign in to apply for Cloud Agent access.');
    expect(api.verifyAccountEmailCode).toHaveBeenCalledWith('user@example.test', '123456');
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeInTheDocument();
  });
});

describe('a refused sign-in', () => {
  afterEach(() => localStorage.clear());
  /** Sign in with a password; the options name a phone tab, so their arrival shows. */
  async function refusedWith(code: string, status: number) {
    vi.mocked(api.getAuthOptions).mockResolvedValue({
      max_accounts_per_browser: 5,
      phone: { enabled: true, default_country_code: '86', allowed_prefixes: ['+86'] },
    } as api.AuthOptions);
    vi.mocked(api.loginAccount).mockRejectedValue(
      new APIError(code, 'The server’s words.', status),
    );
    render(
      <LocaleProvider>
        <LocalLogin signupEnabled />
      </LocaleProvider>,
    );
    const zh = localStorage.getItem(LOCALE_STORAGE_KEY) === 'zh-CN';
    await screen.findByRole('tab', { name: zh ? '手机验证码' : 'Phone code' });
    fill(zh ? '邮箱或用户名' : 'Email or username', 'ada');
    fill(zh ? '密码' : 'Password', 'Goodpass123');
    fireEvent.submit(
      screen.getByRole('button', { name: zh ? '登录' : 'Sign in' }).closest('form')!,
    );
    return screen.findByRole('alert');
  }
  it('names the username too when the password is wrong', async () => {
    expect(await refusedWith('invalid_credentials', 401)).toHaveTextContent(
      'The email, username or password is incorrect.',
    );
  });
  it.each([
    ['invalid_credentials', 401, '邮箱、用户名或密码不正确。'],
    ['rate_limited', 429, '尝试次数过多，请稍后再试。'],
    ['email_not_verified', 403, '邮箱尚未验证。请打开验证邮件中的链接。'],
    ['account_deleted', 403, '此账号已被删除。'],
    ['browser_full', 409, '本浏览器已登录的账号数已达上限（5）。请先退出一个。'],
  ])('says %s in the page’s language', async (code, status, said) => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    expect(await refusedWith(code, status)).toHaveTextContent(said);
  });
  it('says any other refusal in the server’s words', async () => {
    expect(await refusedWith('account_suspended', 403)).toHaveTextContent('The server’s words.');
  });
});
