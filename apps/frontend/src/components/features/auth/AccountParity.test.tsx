// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as api from '@/lib/api/accounts';
import * as self from '@/lib/api/accountSelf';
import * as settings from '@/lib/api/adminConfiguration';
import { announceSignOut } from '@/lib/auth/sessionSync';
import { APIError } from '@/lib/utils/errors';
import { SiteConfigProvider } from '@/components/providers/SiteConfigProvider';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';
import { SignupPage } from './SignupPage';
import { LocalLogin } from './LocalLogin';
import { BrowserAccounts } from './BrowserAccounts';
import { AccountSecurity } from './AccountSecurity';
import { FirstRunSetup } from './FirstRunSetup';
import { composerDraftStorageKey } from '@/components/features/agents/composer/useComposerDraft';
import { sideChatKeys } from '@/components/features/agents/conversation/sideChatStorage';
import { expectReady, expectWaiting, held, press } from '@/test/heldRequest';
import { accountIdentity, phoneAuthOptions } from '@/test/accounts';
import { configurationOf } from '@/test/settings';

vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams() }));
const auth = vi.hoisted(() => ({ state: { user: null as { is_local_admin?: boolean } | null } }));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => auth,
  useSignedInAccount: () => 'me',
}));
const sync = vi.hoisted(() => ({
  handlers: [] as ((message: { userId: string | null }) => void)[],
}));
vi.mock('@/lib/auth/sessionSync', () => ({
  announceSession: vi.fn(),
  announceSignOut: vi.fn(),
  listenForSession: (handler: (message: { userId: string | null }) => void) => {
    sync.handlers.push(handler);
    return () => undefined;
  },
}));
vi.mock('@/lib/api/accounts', () => ({
  getAuthOptions: vi.fn(),
  signupAccount: vi.fn(),
  signupPhone: vi.fn(),
  sendPhoneCode: vi.fn(),
  verifyAccountEmailCode: vi.fn(),
  loginAccount: vi.fn(),
  loginPhone: vi.fn(),
  listBrowserAccounts: vi.fn(),
  switchAccount: vi.fn(),
  removeBrowserAccount: vi.fn(),
  signOutEverywhereHere: vi.fn(),
  createSetupAdmin: vi.fn(),
}));
vi.mock('@/lib/api/adminConfiguration', async (original) => ({
  ...(await original<typeof settings>()),
  getConfiguration: vi.fn(),
  saveApplicationSetting: vi.fn(),
}));
vi.mock('@/lib/api/accountSelf', () => ({
  getOwnAccount: vi.fn(),
  changePassword: vi.fn(),
  requestEmailBind: vi.fn(),
  bindPhone: vi.fn(),
  removePhone: vi.fn(),
  deleteOwnAccount: vi.fn(),
}));

const OPTIONS = phoneAuthOptions({
  terms_url: 'https://lab.example.edu/terms',
});
const IDENTITY = accountIdentity();
const assign = vi.fn();
const steps = () => screen.getAllByRole('listitem').map((item) => item.textContent);
const currentStep = () =>
  screen.getAllByRole('listitem').find((item) => item.getAttribute('aria-current') === 'step')
    ?.textContent;
function fill(label: string | RegExp, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}
async function agreeToTerms() {
  fireEvent.click(await screen.findByRole('button', { name: 'Agree' }));
}
function writeDrafts(...userIds: string[]) {
  localStorage.clear();
  sessionStorage.clear();
  for (const userId of userIds) {
    localStorage.setItem(composerDraftStorageKey(userId, 'thread'), 'unsent');
    sessionStorage.setItem(sideChatKeys(userId, 'thread', 'side').draft, 'unsent');
  }
}
const composerDraft = (userId: string) =>
  localStorage.getItem(composerDraftStorageKey(userId, 'thread'));
const sideChatDraft = (userId: string) =>
  sessionStorage.getItem(sideChatKeys(userId, 'thread', 'side').draft);
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.getAuthOptions).mockResolvedValue(OPTIONS);
  Object.defineProperty(window, 'location', {
    value: { assign, origin: 'https://agent.example.edu' },
    writable: true,
  });
});
afterEach(cleanup);

describe('sign-up', () => {
  it('asks for the Terms first and sends the name, use case and agreement with the account', async () => {
    vi.mocked(api.signupAccount).mockResolvedValue({ ok: true });
    render(<SignupPage />);
    const button = await screen.findByRole('button', { name: 'Create account' });
    expect(button).toBeDisabled();
    // The deployment published only a link: it opens in a new tab, never here.
    const dialog = await screen.findByRole('dialog', { name: 'Terms of Service' });
    const link = within(dialog).getByRole('link', { name: 'Open the Terms of Service' });
    expect(link).toHaveAttribute('href', 'https://lab.example.edu/terms');
    expect(link).toHaveAttribute('target', '_blank');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
    fill('Name', 'Ada Lovelace');
    fill('How will you use Cloud Agent?', 'Thesis experiments');
    expect(button).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Read and agree' }));
    await agreeToTerms();
    fill('Email', 'ada@example.edu');
    fill('Password', 'Goodpass123');
    fill('Confirm password', 'Goodpass123');
    fireEvent.submit(screen.getByRole('button', { name: 'Create account' }).closest('form')!);
    await waitFor(() =>
      expect(api.signupAccount).toHaveBeenCalledWith('ada@example.edu', 'Goodpass123', {
        user_name: 'Ada Lovelace',
        use_case: 'Thesis experiments',
        accepted_tos: true,
        turnstile_token: undefined,
      }),
    );
  });
  it('signs up with a phone code when the deployment offers it', async () => {
    vi.mocked(api.sendPhoneCode).mockResolvedValue({ ok: true, retry_after: 60 });
    vi.mocked(api.signupPhone).mockResolvedValue({ ok: true, requires_approval: true });
    render(<SignupPage />);
    fireEvent.click(await screen.findByRole('tab', { name: 'Phone number' }));
    expect(screen.getByLabelText('Phone number')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create account' })).toBeDisabled();
    await agreeToTerms();
    fill('Phone number', '13800138000');
    fireEvent.click(screen.getByRole('button', { name: 'Send code' }));
    await waitFor(() =>
      expect(api.sendPhoneCode).toHaveBeenCalledWith('13800138000', 'signup', undefined),
    );
    // Held, not disabled: it is the button just pressed, and it keeps focus.
    const again = await screen.findByRole('button', { name: 'Send again in 60s' });
    expect(again).toBeEnabled();
    expect(again).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(again);
    expect(api.sendPhoneCode).toHaveBeenCalledOnce();
    fill('Verification code', '123456');
    fireEvent.submit(screen.getByRole('button', { name: 'Create account' }).closest('form')!);
    expect(await screen.findByText(/waits for an administrator/)).toBeInTheDocument();
    expect(steps()).toEqual(['Account', 'Get access']);
    expect(currentStep()).toBe('Get access');
  });
  it('offers no phone sign-up while only phone sign-in is enabled', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue({ ...OPTIONS, phone_signup_enabled: false });
    render(<SignupPage />);
    expect(await screen.findByLabelText('Email')).toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: 'Phone number' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Phone number')).not.toBeInTheDocument();
  });
  it('shows the email check among the steps only for an email sign-up that needs one', async () => {
    vi.mocked(api.signupAccount).mockResolvedValue({ ok: true });
    render(<SignupPage />);
    await agreeToTerms();
    expect(steps()).toEqual(['Account', 'Verify email', 'Get access']);
    expect(currentStep()).toBe('Account');
    fireEvent.click(screen.getByRole('tab', { name: 'Phone number' }));
    expect(steps()).toEqual(['Account', 'Get access']);
    fireEvent.click(screen.getByRole('tab', { name: 'Email' }));
    fill('Email', 'ada@example.edu');
    fill('Password', 'Goodpass123');
    fill('Confirm password', 'Goodpass123');
    fireEvent.submit(screen.getByRole('button', { name: 'Create account' }).closest('form')!);
    await waitFor(() => expect(currentStep()).toBe('Verify email'));
    expect(await screen.findByText(/a verification link is on its way/)).toBeInTheDocument();
    expect(screen.queryByLabelText('Code from the email')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Resend verification email' })).toBeInTheDocument();
  });
  it('takes the code from the verification mail on the page that signed up', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue({ ...OPTIONS, email_code: true });
    vi.mocked(api.signupAccount).mockResolvedValue({ ok: true });
    vi.mocked(api.verifyAccountEmailCode).mockResolvedValue({ ok: true });
    render(<SignupPage />);
    await agreeToTerms();
    fill('Email', ' ada@example.edu ');
    fill('Password', 'Goodpass123');
    fill('Confirm password', 'Goodpass123');
    fireEvent.submit(screen.getByRole('button', { name: 'Create account' }).closest('form')!);
    // Mail to an address that only its link proves shows no code, and the page cannot say which
    // addresses those are.
    expect(
      await screen.findByText(/Open its link or, if it shows a 6-digit code, enter the code below/),
    ).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Check your email' })).toBeInTheDocument();
    expect(currentStep()).toBe('Verify email');
    expect(screen.queryByLabelText('Email')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Password')).not.toBeInTheDocument();
    fill('Code from the email', '123456');
    fireEvent.submit(screen.getByRole('button', { name: 'Verify email' }).closest('form')!);
    await screen.findByText('Email verified. Sign in to apply for Cloud Agent access.');
    expect(api.verifyAccountEmailCode).toHaveBeenCalledWith('ada@example.edu', '123456', undefined);
    expect(currentStep()).toBe('Get access');
    expect(screen.queryByText(/is on its way/)).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Resend verification email' })).toBeNull();
  });
  it('names the application the deployment configured, never the upstream default', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue({ ...OPTIONS, email_code: true });
    vi.mocked(api.signupAccount).mockResolvedValue({ ok: true });
    vi.mocked(api.verifyAccountEmailCode).mockResolvedValue({ ok: true });
    const config = {
      ...NEUTRAL_SITE_CONFIG,
      branding: { ...NEUTRAL_SITE_CONFIG.branding, appName: 'Free Agent' },
    };
    render(
      <SiteConfigProvider config={config}>
        <SignupPage />
      </SiteConfigProvider>,
    );
    await agreeToTerms();
    expect(screen.getByLabelText('How will you use Free Agent?')).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent('Cloud Agent');
    fill('Email', 'ada@example.edu');
    fill('Password', 'Goodpass123');
    fill('Confirm password', 'Goodpass123');
    fireEvent.submit(screen.getByRole('button', { name: 'Create account' }).closest('form')!);
    await screen.findByLabelText('Code from the email');
    fill('Code from the email', '123456');
    fireEvent.submit(screen.getByRole('button', { name: 'Verify email' }).closest('form')!);
    await screen.findByText('Email verified. Sign in to apply for Free Agent access.');
    expect(document.body).not.toHaveTextContent('Cloud Agent');
  });
  it('says sign-up is closed when neither method is open', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue({
      ...OPTIONS,
      signup_enabled: false,
      phone_signup_enabled: false,
    });
    render(<SignupPage />);
    expect(await screen.findByText('Account registration unavailable')).toBeInTheDocument();
  });
});

describe('sign-in', () => {
  it('signs in with a phone code and points to first-run setup when it is pending', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue({ ...OPTIONS, setup_required: true });
    vi.mocked(api.loginPhone).mockResolvedValue({
      id: 'acct',
      agent_access: { allowed: true, permissions: ['agent.use'] },
    } as never);
    render(<LocalLogin signupEnabled />);
    expect(
      await screen.findByRole('link', { name: 'Create the first administrator' }),
    ).toHaveAttribute('href', '/setup/administrator');
    fireEvent.click(screen.getByRole('tab', { name: 'Phone code' }));
    fill('Phone number', '+8613800138000');
    fill('Verification code', '654321');
    fireEvent.submit(screen.getByRole('button', { name: 'Sign in' }).closest('form')!);
    await waitFor(() => expect(api.loginPhone).toHaveBeenCalledWith('+8613800138000', '654321'));
    expect(assign).toHaveBeenCalledWith('/');
  });
});

describe('the accounts on this browser', () => {
  it('switches to a signed-in account and marks the one that is signed out', async () => {
    vi.mocked(api.listBrowserAccounts).mockResolvedValue({
      max_accounts: 5,
      accounts: [
        {
          id: 'a',
          label: 'a@example.edu',
          user_name: null,
          active: true,
          signed_in: true,
          agent_access: true,
        },
        {
          id: 'b',
          label: 'b@example.edu',
          user_name: null,
          active: false,
          signed_in: true,
          agent_access: false,
        },
        {
          id: 'c',
          label: 'c@example.edu',
          user_name: null,
          active: false,
          signed_in: false,
          agent_access: null,
        },
      ],
    });
    vi.mocked(api.switchAccount).mockResolvedValue({ id: 'b' } as never);
    render(<BrowserAccounts />);
    expect(await screen.findByText('Signed in · no Agent access')).toBeInTheDocument();
    expect(screen.getByText('Signed out')).toBeInTheDocument();
    const button = screen.getByRole('button', { name: 'Switch' });
    press(button);
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/'));
    expect(api.switchAccount).toHaveBeenCalledWith('b');
    // Until this page has gone, a second press switches nothing.
    await act(async () => {});
    expectWaiting(button, api.switchAccount);
    expect(button).toHaveAttribute('aria-busy', 'true');
    await act(async () => window.dispatchEvent(new Event('pageshow')));
    expectReady(button);
  });
  it('forgets the unsent drafts of an account only once it left this browser', async () => {
    const entry = { user_name: null, active: false, signed_in: true, agent_access: true };
    vi.mocked(api.listBrowserAccounts).mockResolvedValue({
      max_accounts: 5,
      accounts: ['a', 'b'].map((id) => ({ ...entry, id, label: id })),
    });
    vi.mocked(api.removeBrowserAccount)
      .mockRejectedValueOnce(new APIError('unavailable', 'Try again shortly.', 503))
      .mockResolvedValueOnce({ max_accounts: 5, accounts: [] });
    vi.mocked(api.signOutEverywhereHere).mockResolvedValue({ ok: true });
    writeDrafts('a', 'b');
    render(<BrowserAccounts />);

    fireEvent.click((await screen.findAllByRole('button', { name: 'Sign out' }))[0]);
    await screen.findByText('Try again shortly.');
    expect(composerDraft('a')).toBe('unsent');
    expect(announceSignOut).not.toHaveBeenCalled();

    fireEvent.click(screen.getAllByRole('button', { name: 'Sign out' })[0]);
    await waitFor(() => expect(composerDraft('a')).toBeNull());
    expect(sideChatDraft('a')).toBeNull();
    expect(composerDraft('b')).toBe('unsent');
    expect(sideChatDraft('b')).toBe('unsent');
    // For this browser's other tabs, which keep some of the drafts by themselves.
    expect(announceSignOut).toHaveBeenLastCalledWith(['a']);

    fireEvent.click(await screen.findByRole('button', { name: 'Sign out of all accounts' }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/login'));
    expect(composerDraft('b')).toBeNull();
    expect(sideChatDraft('b')).toBeNull();
    expect(announceSignOut).toHaveBeenLastCalledWith(['a', 'b']);
  });
  it('marks the account in use as signed out once its session has ended', async () => {
    // Its session ended elsewhere (a password change, an expiry) while it was
    // still this browser's active account: the row offers Sign in, so it must
    // not also say the account is in use.
    vi.mocked(api.listBrowserAccounts).mockResolvedValue({
      max_accounts: 5,
      accounts: [
        {
          id: 'a',
          label: 'a@example.edu',
          user_name: null,
          active: true,
          signed_in: false,
          agent_access: null,
        },
        {
          id: 'b',
          label: 'b@example.edu',
          user_name: null,
          active: false,
          signed_in: true,
          agent_access: true,
        },
      ],
    });
    render(<BrowserAccounts />);
    const row = (await screen.findByText('a@example.edu')).closest('li')!;
    expect(within(row).getByText('Signed out')).toBeInTheDocument();
    expect(within(row).getByRole('link', { name: 'Sign in' })).toHaveAttribute(
      'href',
      '/login?add=1',
    );
    expect(screen.queryByText('In use')).toBeNull();
  });
  it('reloads the list when another tab changes the accounts (review F10)', async () => {
    sync.handlers.length = 0;
    vi.mocked(api.listBrowserAccounts).mockResolvedValue({
      max_accounts: 5,
      accounts: [],
    });
    render(<BrowserAccounts />);
    await waitFor(() => expect(api.listBrowserAccounts).toHaveBeenCalledTimes(1));
    expect(sync.handlers).toHaveLength(1);
    sync.handlers[0]({ userId: 'b' });
    await waitFor(() => expect(api.listBrowserAccounts).toHaveBeenCalledTimes(2));
  });
});

describe('account security', () => {
  const open = async (name: string) => fireEvent.click(await screen.findByRole('button', { name }));
  it('changes the password with the current one', async () => {
    vi.mocked(self.getOwnAccount).mockResolvedValue(IDENTITY);
    vi.mocked(self.changePassword).mockResolvedValue({ ok: true });
    render(<AccountSecurity />);
    expect(await screen.findByText('me@example.edu', { selector: 'span' })).toBeInTheDocument();
    expect(screen.queryByLabelText('Current password')).toBeNull();
    await open('Change password');
    fill('Current password', 'Oldpass123');
    fill('New password', 'Newpass123');
    fill('Confirm password', 'Newpass123');
    fireEvent.click(screen.getByRole('button', { name: 'Save password' }));
    await waitFor(() =>
      expect(self.changePassword).toHaveBeenCalledWith({
        old_password: 'Oldpass123',
        phone_code: undefined,
        new_password: 'Newpass123',
      }),
    );
    expect(await screen.findByText(/Password saved/)).toBeInTheDocument();
    expect(screen.queryByLabelText('Current password')).toBeNull();
    expect(screen.getByRole('button', { name: 'Change password' })).toHaveFocus();
  });
  it('keeps a refused change open with its error', async () => {
    vi.mocked(self.getOwnAccount).mockResolvedValue(IDENTITY);
    vi.mocked(self.requestEmailBind).mockRejectedValue(new Error('Wrong password.'));
    render(<AccountSecurity />);
    await open('Change email');
    fill('New email address', 'new@example.edu');
    fill('Current password', 'Badpass123');
    fireEvent.submit(
      screen.getByRole('button', { name: 'Send confirmation link' }).closest('form')!,
    );
    expect(await screen.findByRole('alert')).toHaveTextContent('Wrong password.');
    expect(screen.getByLabelText('New email address')).toHaveValue('new@example.edu');
  });
  it('discards what was typed on Cancel or Esc, but not while a change is pending', async () => {
    vi.mocked(self.getOwnAccount).mockResolvedValue(IDENTITY);
    let answer: (value: { ok: boolean }) => void = () => undefined;
    vi.mocked(self.changePassword).mockReturnValue(new Promise((resolve) => (answer = resolve)));
    render(<AccountSecurity />);
    await open('Change password');
    expect(screen.getByLabelText('Current password')).toHaveFocus();
    fill('Current password', 'Oldpass123');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByLabelText('Current password')).toBeNull();
    expect(screen.getByRole('button', { name: 'Change password' })).toHaveFocus();
    await open('Change password');
    expect(screen.getByLabelText('Current password')).toHaveValue('');
    fill('Current password', 'Oldpass123');
    fireEvent.keyDown(screen.getByLabelText('Current password'), { key: 'Escape' });
    expect(screen.queryByLabelText('Current password')).toBeNull();
    await open('Change password');
    expect(screen.getByLabelText('Current password')).toHaveValue('');
    fill('Current password', 'Oldpass123');
    fill('New password', 'Newpass123');
    fill('Confirm password', 'Newpass123');
    const save = screen.getByRole('button', { name: 'Save password' });
    fireEvent.click(save);
    const cancel = screen.getByRole('button', { name: 'Cancel' });
    await waitFor(() => expect(cancel).toHaveAttribute('aria-disabled', 'true'));
    expect(save).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(cancel);
    fireEvent.keyDown(screen.getByLabelText('Current password'), { key: 'Escape' });
    fireEvent.click(save);
    expect(screen.getByLabelText('Current password')).toBeInTheDocument();
    expect(self.changePassword).toHaveBeenCalledTimes(1);
    answer({ ok: true });
    expect(await screen.findByText(/Password saved/)).toBeInTheDocument();
  });
  it('shows the sign-in details without a link to the browser’s accounts', async () => {
    vi.mocked(self.getOwnAccount).mockResolvedValue({
      ...IDENTITY,
      login_name: 'ada',
      email_verified: false,
      user_name: 'Ada',
    });
    render(<AccountSecurity />);
    expect(await screen.findByText('ada')).toBeInTheDocument();
    expect(screen.getByText('Not verified')).toBeInTheDocument();
    expect(screen.getByText('Not added')).toBeInTheDocument();
    expect(screen.queryByRole('link')).toBeNull();
    expect(screen.queryByText('Accounts on this browser')).toBeNull();
  });
  it('confirms an account without a password with a code to its own number', async () => {
    vi.mocked(self.getOwnAccount).mockResolvedValue({
      ...IDENTITY,
      login_name: 'me',
      email: null,
      email_verified: false,
      has_password: false,
      phone: '+8613800138000',
      label: '+8613800138000',
    });
    render(<AccountSecurity />);
    await open('Set a password');
    expect(screen.getByText(/A code will be sent to your verified number/)).toBeInTheDocument();
    expect(screen.queryByLabelText('Current password')).toBeNull();
  });
  it('adds a number only with its code and the owner’s proof', async () => {
    vi.mocked(self.getOwnAccount).mockResolvedValue(IDENTITY);
    vi.mocked(api.sendPhoneCode).mockResolvedValue({ ok: true, retry_after: 60 });
    vi.mocked(self.bindPhone).mockResolvedValue({ ...IDENTITY, phone: '+8613800138000' });
    render(<AccountSecurity />);
    await open('Add phone number');
    const form = screen.getByRole('group', { name: 'Add phone number' });
    fill('Phone number', '13800138000');
    fireEvent.click(within(form).getByRole('button', { name: 'Send code' }));
    await waitFor(() =>
      expect(api.sendPhoneCode).toHaveBeenCalledWith('13800138000', 'bind', undefined),
    );
    fill('Verification code', '123456');
    fill('Current password', 'Oldpass123');
    fireEvent.click(within(form).getByRole('button', { name: 'Add phone number' }));
    await waitFor(() =>
      expect(self.bindPhone).toHaveBeenCalledWith('13800138000', '123456', {
        password: 'Oldpass123',
      }),
    );
    expect(await screen.findByText('Phone number added.')).toBeInTheDocument();
  });
  it('removes the number with the owner’s proof', async () => {
    vi.mocked(self.getOwnAccount)
      .mockResolvedValueOnce({ ...IDENTITY, phone: '+8613800138000' })
      .mockResolvedValue(IDENTITY);
    vi.mocked(self.removePhone).mockResolvedValue(IDENTITY);
    render(<AccountSecurity />);
    await open('Remove phone number');
    expect(screen.getByText(/will no longer sign in to this account/)).toBeInTheDocument();
    fill('Current password', 'Oldpass123');
    fireEvent.click(screen.getByRole('button', { name: 'Remove phone number' }));
    await waitFor(() => expect(self.removePhone).toHaveBeenCalledWith({ password: 'Oldpass123' }));
    expect(await screen.findByText(/Phone number removed/)).toBeInTheDocument();
    expect(self.getOwnAccount).toHaveBeenCalledTimes(2);
  });
  it('confirms removing a number without a password by a code to it, and says why it stays', async () => {
    vi.mocked(self.getOwnAccount).mockResolvedValue({
      ...IDENTITY,
      email: null,
      email_verified: false,
      has_password: false,
      phone: '+8613800138000',
      label: '+8613800138000',
    });
    vi.mocked(api.sendPhoneCode).mockResolvedValue({ ok: true, retry_after: 60 });
    vi.mocked(self.removePhone).mockRejectedValue(
      new APIError('last_sign_in_method', 'Add an email address and a password first.', 409),
    );
    render(<AccountSecurity />);
    await open('Remove phone number');
    expect(screen.queryByLabelText('Current password')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Send code' }));
    await waitFor(() =>
      expect(api.sendPhoneCode).toHaveBeenCalledWith('+8613800138000', 'remove_phone', undefined),
    );
    fill('Verification code', '654321');
    fireEvent.click(screen.getByRole('button', { name: 'Remove phone number' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Add an email address and a password first.',
    );
    expect(self.removePhone).toHaveBeenCalledWith({ phone_code: '654321' });
  });
  it('deletes only once the identifier is typed, and never for an administrator', async () => {
    vi.mocked(self.getOwnAccount).mockResolvedValue(IDENTITY);
    vi.mocked(self.deleteOwnAccount).mockResolvedValue({ ok: true });
    writeDrafts('me', 'other');
    const { unmount } = render(<AccountSecurity />);
    await open('Delete account');
    // The section's heading says it; the row under it does not say it again.
    expect(screen.getAllByText('Delete account')).toEqual([
      screen.getByRole('heading', { name: 'Delete account' }),
    ]);
    const button = screen.getByRole('button', { name: 'Delete my account' });
    expect(button).toBeDisabled();
    fill('Type me@example.edu to confirm', 'ME@example.edu');
    fill('Current password', 'Oldpass123');
    fireEvent.click(screen.getByRole('button', { name: 'Delete my account' }));
    await waitFor(() =>
      expect(self.deleteOwnAccount).toHaveBeenCalledWith('ME@example.edu', {
        password: 'Oldpass123',
      }),
    );
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/login'));
    expect(composerDraft('me')).toBeNull();
    expect(sideChatDraft('me')).toBeNull();
    expect(announceSignOut).toHaveBeenCalledWith(['me']);
    expect(composerDraft('other')).toBe('unsent');
    unmount();
    render(<AccountSecurity isAdmin />);
    expect(await screen.findByText(/cannot delete itself/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Delete account' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Delete my account' })).toBeNull();
  });
});

const settingsWith = (webAddress: string, revision = 3): settings.Configuration =>
  configurationOf(
    { 'application/web_base_url': { value: webAddress } },
    { application: { revision } },
  );
async function createAdministrator() {
  vi.mocked(api.getAuthOptions).mockResolvedValue({ ...OPTIONS, setup_required: true });
  vi.mocked(api.createSetupAdmin).mockResolvedValue({ id: 'root' } as never);
  render(<FirstRunSetup />);
  expect(currentStep()).toBe('Administrator');
  fill('Setup code', 'ABCD-EFGH-JKLM');
  fill('Username', 'root');
  fill('Password', 'Goodpass123');
  fill('Confirm password', 'Goodpass123');
  fireEvent.submit(screen.getByRole('button', { name: 'Create administrator' }).closest('form')!);
  await screen.findByRole('heading', { name: 'Confirm the site address' });
}
const siteField = () => screen.getByLabelText('Web address') as HTMLInputElement;
const saveButton = () => screen.getByRole('button', { name: 'Save and continue' });
const readySaveButton = () => screen.findByRole('button', { name: 'Save and continue' });

describe('first-run setup', () => {
  afterEach(() => {
    auth.state.user = null;
  });
  it('creates the administrator with the setup code, then asks for the site address, which can be skipped to add a server', async () => {
    vi.mocked(settings.getConfiguration).mockResolvedValue(settingsWith(''));
    await createAdministrator();
    expect(api.createSetupAdmin).toHaveBeenCalledWith({
      setup_code: 'ABCD-EFGH-JKLM',
      login_name: 'root',
      password: 'Goodpass123',
      display_name: undefined,
    });
    expect(steps()).toEqual(['Administrator', 'Site address', 'First server']);
    expect(currentStep()).toBe('Site address');
    expect(assign).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Skip for now' }));
    expect(assign).toHaveBeenCalledWith('/admin/servers');
    expect(settings.saveApplicationSetting).not.toHaveBeenCalled();
  });
  it('prefills an unset address with this page’s origin and saves it at the read revision', async () => {
    vi.mocked(settings.getConfiguration).mockResolvedValue(settingsWith('', 7));
    vi.mocked(settings.saveApplicationSetting).mockResolvedValue();
    await createAdministrator();
    await waitFor(() => expect(settings.getConfiguration).toHaveBeenCalled());
    expect(siteField().value).toBe('https://agent.example.edu');
    expect(screen.queryByText(/already saved/)).toBeNull();
    fill('Web address', ' https://lab.example.edu ');
    fireEvent.click(await readySaveButton());
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/admin/servers'));
    expect(settings.saveApplicationSetting).toHaveBeenCalledExactlyOnceWith(
      'web_base_url',
      'https://lab.example.edu',
      7,
    );
  });
  it('shows why the API refused the address and stays on the step', async () => {
    vi.mocked(settings.getConfiguration).mockResolvedValue(settingsWith(''));
    vi.mocked(settings.saveApplicationSetting).mockRejectedValue(
      new APIError('settings_refused', 'web_base_url must be an http(s) URL', 422),
    );
    await createAdministrator();
    await waitFor(() => expect(settings.getConfiguration).toHaveBeenCalled());
    fireEvent.click(await readySaveButton());
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'web_base_url must be an http(s) URL',
    );
    expect(assign).not.toHaveBeenCalled();
    expectReady(saveButton());
  });
  const replacedBy = (theirs: object) =>
    new APIError('configuration_changed', 'Someone changed a setting you reviewed.', 409, {
      settings: [{ document: 'application', key: 'web_base_url', revision: 9, ...theirs }],
    });
  it('asks which address to use when somebody else saved one meanwhile', async () => {
    vi.mocked(settings.getConfiguration).mockResolvedValue(settingsWith('', 7));
    vi.mocked(settings.saveApplicationSetting)
      .mockRejectedValueOnce(replacedBy({ value: 'https://lab.example.edu', by: 'Ben Holt' }))
      .mockResolvedValueOnce();
    await createAdministrator();
    fireEvent.click(await readySaveButton());
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Ben Holt saved https://lab.example.edu meanwhile. Save again to replace it with yours.',
    );
    expect(siteField().value).toBe('https://agent.example.edu');
    expect(screen.queryByText(/already saved/)).toBeNull();
    fireEvent.click(saveButton());
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/admin/servers'));
    expect(vi.mocked(settings.saveApplicationSetting).mock.calls).toEqual([
      ['web_base_url', 'https://agent.example.edu', 7],
      ['web_base_url', 'https://agent.example.edu', 9],
    ]);
  });
  it('goes on with the address somebody else saved, without a save of its own', async () => {
    vi.mocked(settings.getConfiguration).mockResolvedValue(settingsWith('', 7));
    vi.mocked(settings.saveApplicationSetting).mockRejectedValueOnce(
      replacedBy({ value: 'https://lab.example.edu' }),
    );
    await createAdministrator();
    fireEvent.click(await readySaveButton());
    expect(await screen.findByRole('alert')).toHaveTextContent(/^Somebody else saved/);
    fireEvent.click(screen.getByRole('button', { name: 'Use the saved address' }));
    expect(siteField().value).toBe('https://lab.example.edu');
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Use the saved address' })).toBeNull();
    fireEvent.click(saveButton());
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/admin/servers'));
    expect(settings.saveApplicationSetting).toHaveBeenCalledOnce();
  });
  it('says that somebody else removed the address that was there', async () => {
    vi.mocked(settings.getConfiguration).mockResolvedValue(settingsWith('https://old.example', 7));
    vi.mocked(settings.saveApplicationSetting)
      .mockRejectedValueOnce(replacedBy({ value: '', by: 'Ben Holt' }))
      .mockResolvedValueOnce();
    await createAdministrator();
    await waitFor(() => expect(siteField().value).toBe('https://old.example'));
    fill('Web address', 'https://lab.example.edu');
    fireEvent.click(await readySaveButton());
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Ben Holt removed the saved address meanwhile. Save again to use yours.',
    );
    expect(screen.queryByRole('button', { name: 'Use the saved address' })).toBeNull();
    fireEvent.click(saveButton());
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/admin/servers'));
  });
  it('goes on after an address that was saved though the server could not load its secrets', async () => {
    vi.mocked(settings.getConfiguration).mockResolvedValue(settingsWith('', 7));
    vi.mocked(settings.saveApplicationSetting).mockRejectedValueOnce(
      new APIError(settings.SAVED_NOT_LOADED, 'The changes are saved, but …', 503),
    );
    await createAdministrator();
    fireEvent.click(await readySaveButton());
    expect(await screen.findByRole('alert')).toHaveTextContent('The changes are saved, but …');
    expect(assign).not.toHaveBeenCalled();
    fireEvent.click(saveButton());
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/admin/servers'));
    expect(settings.saveApplicationSetting).toHaveBeenCalledOnce();
  });
  it.each([
    ['no answer came', new APIError('NETWORK_ERROR', 'Failed to fetch')],
    ['the gateway gave up', new APIError('upstream', 'Bad gateway', 502)],
  ])('sends the earlier address again after a save of which %s', async (_when, lost) => {
    vi.mocked(settings.getConfiguration).mockResolvedValue(settingsWith('https://old.example', 7));
    vi.mocked(settings.saveApplicationSetting)
      .mockRejectedValueOnce(lost)
      .mockRejectedValueOnce(replacedBy({ value: 'https://lab.example.edu', by: 'root' }))
      .mockResolvedValueOnce();
    await createAdministrator();
    await waitFor(() => expect(siteField().value).toBe('https://old.example'));
    fill('Web address', 'https://lab.example.edu');
    fireEvent.click(await readySaveButton());
    await screen.findByRole('alert');
    // The new address may be the saved one by now.
    fill('Web address', 'https://old.example');
    expect(screen.queryByText(/already saved/)).toBeNull();
    fireEvent.click(await readySaveButton());
    expect(await screen.findByText(/saved https:\/\/lab\.example\.edu/)).toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
    fireEvent.click(saveButton());
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/admin/servers'));
    expect(vi.mocked(settings.saveApplicationSetting).mock.calls).toEqual([
      ['web_base_url', 'https://lab.example.edu', 7],
      ['web_base_url', 'https://old.example', 7],
      ['web_base_url', 'https://old.example', 9],
    ]);
  });
  it('cannot save before the saved settings are read, so a slow read keeps a saved address', async () => {
    const answer = held<settings.Configuration>();
    vi.mocked(settings.getConfiguration).mockReturnValue(answer.promise);
    await createAdministrator();
    const waiting = screen.getByRole('button', { name: 'Reading the saved settings…' });
    expect(waiting).toBeDisabled();
    fireEvent.click(waiting);
    expect(settings.saveApplicationSetting).not.toHaveBeenCalled();
    answer.resolve(settingsWith('https://saved.example.edu', 3));
    await waitFor(() => expect(siteField().value).toBe('https://saved.example.edu'));
    expect(screen.getByText(/This address is already saved/)).toBeInTheDocument();
    fireEvent.click(await readySaveButton());
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/admin/servers'));
    expect(settings.saveApplicationSetting).not.toHaveBeenCalled();
  });
  it('offers to read the settings again when the first read failed, and saves at that revision', async () => {
    vi.mocked(settings.getConfiguration)
      .mockRejectedValueOnce(new Error('Settings cannot be loaded.'))
      .mockResolvedValueOnce(settingsWith('', 4));
    vi.mocked(settings.saveApplicationSetting).mockResolvedValue();
    await createAdministrator();
    expect(await screen.findByRole('alert')).toHaveTextContent('Settings cannot be loaded.');
    expect(screen.getByRole('button', { name: 'Reading the saved settings…' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Read the saved settings again' }));
    fireEvent.click(await readySaveButton());
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/admin/servers'));
    expect(settings.saveApplicationSetting).toHaveBeenCalledExactlyOnceWith(
      'web_base_url',
      'https://agent.example.edu',
      4,
    );
    expect(settings.getConfiguration).toHaveBeenCalledTimes(2);
  });
  it('takes the administrator, signed in, back to the site address after a reload', async () => {
    vi.mocked(api.getAuthOptions).mockResolvedValue({ ...OPTIONS, setup_required: false });
    vi.mocked(settings.getConfiguration).mockResolvedValue(
      settingsWith('https://saved.example.edu'),
    );
    auth.state.user = { is_local_admin: true };
    render(<FirstRunSetup />);
    await screen.findByRole('heading', { name: 'Confirm the site address' });
    expect(currentStep()).toBe('Site address');
    await waitFor(() => expect(siteField().value).toBe('https://saved.example.edu'));
    fireEvent.click(await readySaveButton());
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/admin/servers'));
    expect(screen.queryByText(/already has an administrator/)).toBeNull();
  });
  it.each([
    ['signed out', null],
    ['signed in without administration', { is_local_admin: false }],
  ])('tells someone %s that the administrator exists', async (_who, user) => {
    vi.mocked(api.getAuthOptions).mockResolvedValue({ ...OPTIONS, setup_required: false });
    auth.state.user = user;
    render(<FirstRunSetup />);
    expect(await screen.findByText(/already has an administrator/)).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Confirm the site address' })).toBeNull();
    expect(settings.getConfiguration).not.toHaveBeenCalled();
  });
});
