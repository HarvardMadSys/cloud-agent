import { agentApiBase } from '@/config/env';
import { fetchWithAuth, jsonOrThrow, safeFetch } from './client';
import { APIError } from '@/lib/utils/errors';
import type { SessionUserApi } from './session';

export interface AuthConfig {
  signup_enabled: boolean;
  /**
   * The provider the sign-in page offers, as in `AuthOptions`, so the page
   * renders with it rather than growing a line once the options are read
   * (#1679). Null when there is none; absent from an older server.
   */
  sign_in_provider?: SignInProvider | null;
}
export type WaitlistStatus = 'not_applied' | 'pending' | 'approved' | 'rejected' | 'revoked';
export interface WaitlistEntry {
  status: WaitlistStatus;
  purpose: string;
  review_reason: string | null;
  version: number;
  submitted_at: string | null;
  reviewed_at: string | null;
}
export interface AccountIdentity {
  locale: string | null;
  /** When the account's language was chosen. */
  locale_chosen_at?: string | null;
  email: string | null;
  email_verified: boolean;
  login_name: string | null;
  phone: string | null;
  has_password: boolean;
  identity_verified: boolean;
  user_name: string | null;
  /**
   * Whether an account at the deployment's sign-in provider is linked to this
   * one. Absent from a server that offers no provider sign-in.
   */
  provider_linked?: boolean;
  label: string;
}
export interface AccountEntry {
  id: string;
  email: string | null;
  email_verified: boolean;
  status: 'active' | 'suspended' | 'deleted';
  is_admin: boolean;
  waitlist: WaitlistEntry;
  created_at: string;
  identity?: AccountIdentity | null;
  admin_note?: string | null;
  suspension_message?: string | null;
  last_login_at?: string | null;
  deleted_at?: string | null;
  erased_at?: string | null;
  reviewed_by?: string | null;
  /** The active teams the account is in, owned ones first; named by the admin list only. */
  teams?: AccountTeam[] | null;
  /**
   * When the account last signed in, sent a message that started a run (not
   * a goal's automatic run) or made a change the audit log records. Read by
   * the admin list and the admin read of one account only.
   */
  last_active_at?: string | null;
  /**
   * The other accounts with this account's name, for an application waiting
   * for review. Read by the admin list and the admin read of one account only;
   * absent or null when no other account has the name.
   */
  same_name?: SameNameAccounts | null;
  running_turns?: RunningTurns;
}
/** `default`: the deployment's cap applies; the other two are the account's own and replace it. */
export type RunningTurnsMode = 'default' | 'unlimited' | 'limited';
/** How many turns the account may run at once. */
export interface RunningTurns {
  mode: RunningTurnsMode;
  /** The account's own cap; null unless `mode` is `limited`. */
  limit: number | null;
  /** The deployment's cap; null when it sets no limit. */
  default_limit: number | null;
}
/** The other accounts with an application's name: how many, and the first few, admins first. */
export interface SameNameAccounts {
  total: number;
  accounts: { id: string; label: string; is_admin: boolean }[];
}
export interface AccountTeam {
  id: string;
  name: string;
  role: 'owner' | 'admin' | 'member';
}
export type AccountAction =
  | 'approve'
  | 'reject'
  | 'revoke'
  | 'suspend'
  | 'restore'
  | 'grant_admin'
  | 'revoke_admin'
  | 'delete'
  | 'resume';

/** The part of a session answer a sign-in page acts on. */
export interface SessionUserApiLike {
  id: string;
  agent_access?: { allowed?: boolean } | null;
}

/** What a local deployment's account pages offer (`GET /v1/auth/options`). */
export interface AuthOptions {
  signup_enabled: boolean;
  phone_signup_enabled: boolean;
  email_delivery: boolean;
  /**
   * Whether verification mail shows a six-digit code, which can be typed in
   * place of opening its link. Absent from an older server: no code.
   */
  email_code?: boolean;
  require_email_verification: boolean;
  phone: { enabled: boolean; default_country_code: string; allowed_prefixes: string[] };
  turnstile_site_key: string;
  terms_url: string;
  terms_text: string;
  /** The deployment's own Terms files by locale; when present they replace the two above. */
  terms_by_locale?: Record<string, string>;
  setup_required: boolean;
  max_accounts_per_browser: number;
  /**
   * The identity provider people can continue with instead of a password, by
   * the name the deployment gave it; null or absent when there is none.
   */
  sign_in_provider?: SignInProvider | null;
  /**
   * Whether continuing with that provider can create an account: one is
   * offered and sign-up is open. It mails nothing, so it can be true while
   * email sign-up is closed for want of mail.
   */
  provider_signup_enabled?: boolean;
}

/** The deployment's sign-in provider, as the sign-in pages name it. */
export interface SignInProvider {
  name: string;
}

/** What finishing a trip to the sign-in provider did. */
type ProviderSignInOutcome = 'signed_in' | 'created' | 'linked';
interface ProviderSignInResult {
  outcome: ProviderSignInOutcome;
  /**
   * The session it opened, as a sign-in returns it. Absent for `linked`,
   * which keeps the session it had.
   */
  session?: SessionUserApi | null;
}
export type PhonePurpose =
  | 'signup'
  | 'login'
  | 'bind'
  | 'delete_account'
  | 'bind_email'
  | 'set_password'
  | 'link_provider'
  | 'unlink_provider'
  | 'remove_phone';
interface BrowserAccount {
  id: string;
  label: string;
  user_name: string | null;
  active: boolean;
  signed_in: boolean;
  agent_access: boolean | null;
}
export interface BrowserAccounts {
  active_account_id: string | null;
  accounts: BrowserAccount[];
  max_accounts: number;
}
/** What the consent and details step adds to an email sign-up. */
export interface SignupDetails {
  user_name?: string;
  use_case: string;
  accepted_tos: boolean;
  turnstile_token?: string;
}

export async function getAuthConfig(signal?: AbortSignal): Promise<AuthConfig> {
  const response = await safeFetch(`${agentApiBase}/v1/auth/config`, { cache: 'no-store', signal });
  const result = await jsonOrThrow<AuthConfig>(response);
  if (!result || typeof result.signup_enabled !== 'boolean')
    throw new APIError('invalid_auth_config', 'Cannot load sign-in options.');
  return result;
}

// Auth failures must not emit AUTH_EXPIRED_EVENT for a different, already open session.
async function authPost<T>(path: string, body: object): Promise<T> {
  return jsonOrThrow<T>(
    await safeFetch(`${agentApiBase}/v1/auth/${path}`, {
      method: 'POST',
      credentials: 'include',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  );
}
/**
 * Sign in with an email or, for an account created without one, its login
 * name.
 */
export const loginAccount = (identifier: string, password: string) =>
  authPost<SessionUserApi>('login', { identifier, password });
export const signupAccount = (email: string, password: string, details?: SignupDetails) =>
  authPost<{ ok: boolean }>('signup', { email, password, ...details });
export const sendPhoneCode = (phone: string, purpose: PhonePurpose, turnstileToken?: string) =>
  authPost<{ ok: boolean; retry_after: number }>('phone/code', {
    phone,
    purpose,
    ...(turnstileToken ? { turnstile_token: turnstileToken } : {}),
  });
export const signupPhone = (details: {
  phone: string;
  code: string;
  user_name?: string;
  use_case: string;
  accepted_tos: boolean;
}) => authPost<{ ok: boolean; requires_approval: boolean }>('phone/signup', details);
export const loginPhone = (phone: string, code: string) =>
  authPost<SessionUserApi>('phone/login', { phone, code });
export const createSetupAdmin = (details: {
  setup_code: string;
  login_name: string;
  password: string;
  display_name?: string;
}) => authPost<SessionUserApi>('setup/admin', details);
export const switchAccount = (accountId: string) =>
  authPost<SessionUserApi>('switch', { account_id: accountId });
export const signOutEverywhereHere = () => authPost<{ ok: boolean }>('logout-all', {});

/**
 * Where to send the browser to sign in with the deployment's identity
 * provider. Pressing the button is the agreement to the Terms the button
 * names. The server binds the trip to this browser with an HttpOnly cookie.
 */
export async function startProviderSignIn(): Promise<string> {
  const started = await authPost<{ authorization_url: string }>('provider/start', {
    accepted_tos: true,
  });
  return started.authorization_url;
}

/**
 * Hand the provider's one-time code and the state back. The server signs in,
 * creates or links the account the provider vouched for. Works once per state.
 */
export const finishProviderSignIn = (code: string, state: string) =>
  authPost<ProviderSignInResult>('provider/finish', { code, state });

export async function getAuthOptions(signal?: AbortSignal): Promise<AuthOptions> {
  return jsonOrThrow<AuthOptions>(
    await safeFetch(`${agentApiBase}/v1/auth/options`, {
      credentials: 'include',
      cache: 'no-store',
      signal,
    }),
  );
}
export async function listBrowserAccounts(signal?: AbortSignal): Promise<BrowserAccounts> {
  return jsonOrThrow<BrowserAccounts>(
    await safeFetch(`${agentApiBase}/v1/auth/accounts`, {
      credentials: 'include',
      cache: 'no-store',
      signal,
    }),
  );
}
export async function removeBrowserAccount(accountId: string): Promise<BrowserAccounts> {
  return jsonOrThrow<BrowserAccounts>(
    await safeFetch(`${agentApiBase}/v1/auth/accounts/${encodeURIComponent(accountId)}`, {
      method: 'DELETE',
      credentials: 'include',
      cache: 'no-store',
    }),
  );
}
/**
 * Redeem a verification or address-binding link. The server takes it from the
 * browser that signed up, or one signed in to the account; anywhere else it
 * refuses with `verification_needs_password` until the account's password is
 * sent with the token.
 */
export const verifyAccountEmail = (token: string, password?: string) =>
  authPost<{ ok: boolean }>(
    'verify-email',
    password === undefined ? { token } : { token, password },
  );
/**
 * Verify an address with the six-digit code its verification mail showed. The
 * code is its link's, and the same browsers may use it: the one that signed
 * up, or one signed in to the account; anywhere else the server refuses with
 * `verification_needs_password` until the account's password is sent with it.
 */
export const verifyAccountEmailCode = (email: string, code: string, password?: string) =>
  authPost<{ ok: boolean }>(
    'verify-email/code',
    password === undefined ? { email, code } : { email, code, password },
  );
export const resendVerification = (email: string) =>
  authPost<{ ok: boolean }>('resend-verification', { email });
export const forgotPassword = (email: string) =>
  authPost<{ ok: boolean }>('forgot-password', { email });
/** `reclaimed` when the reset took back an address accepted unproven at sign-up. */
export const resetPassword = (token: string, password: string) =>
  authPost<{ ok: boolean; reclaimed?: boolean }>('reset-password', { token, password });

export async function getWaitlist(signal?: AbortSignal): Promise<WaitlistEntry> {
  return jsonOrThrow(
    await fetchWithAuth(agentApiBase, '/v1/waitlist', { cache: 'no-store', signal }),
  );
}
export async function submitApplication(purpose: string): Promise<WaitlistEntry> {
  return jsonOrThrow(
    await fetchWithAuth(agentApiBase, '/v1/waitlist', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ purpose }),
    }),
  );
}
export interface AccountFilters {
  accountStatus?: 'active' | 'suspended' | 'deleted' | '';
  q?: string;
  sort?: 'created' | 'last_login';
  /** Only this team's active members. */
  team?: string;
}
export async function listAccounts(
  status: WaitlistStatus | '',
  offset: number,
  signal?: AbortSignal,
  filters: AccountFilters = {},
): Promise<{ accounts: AccountEntry[]; total: number; counts?: Record<string, number> }> {
  const query = new URLSearchParams({ limit: '50', offset: String(offset) });
  if (status) query.set('status', status);
  if (filters.accountStatus) query.set('account_status', filters.accountStatus);
  if (filters.q?.trim()) query.set('q', filters.q.trim());
  if (filters.sort && filters.sort !== 'created') query.set('sort', filters.sort);
  if (filters.team) query.set('team', filters.team);
  return jsonOrThrow(
    await fetchWithAuth(agentApiBase, `/v1/admin/accounts?${query}`, { cache: 'no-store', signal }),
  );
}
export async function updateAccount(
  account: AccountEntry,
  action: AccountAction,
  reason: string,
): Promise<AccountEntry> {
  return jsonOrThrow(
    await fetchWithAuth(agentApiBase, `/v1/admin/accounts/${encodeURIComponent(account.id)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action, reason, expected_version: account.waitlist.version }),
    }),
  );
}
