import { agentApiBase } from '@/config/env';
import { jsonOrThrow, safeFetch } from './client';
import { getJson, jsonRequest, requestJson, withQuery } from './request';
import { APIError } from '@/lib/utils/errors';
import type { SessionUserApi } from './session';

export interface AuthConfig {
  signup_enabled: boolean;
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
  email: string | null;
  email_verified: boolean;
  login_name: string | null;
  phone: string | null;
  has_password: boolean;
  identity_verified: boolean;
  user_name: string | null;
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
  erased_at?: string | null;
  reviewed_by?: string | null;
  /** Active teams, owned ones first; the admin list only. */
  teams?: AccountTeam[] | null;
  /** The last sign-in, owner message that started a run, or audited change; admin reads only. */
  last_active_at?: string | null;
  /** Other accounts with this name, for an application waiting for review; admin reads only. */
  same_name?: SameNameAccounts | null;
  running_turns?: RunningTurns;
}
/** `default`: the deployment's cap applies; the others are the account's own and replace it. */
export type RunningTurnsMode = 'default' | 'unlimited' | 'limited';
export interface RunningTurns {
  mode: RunningTurnsMode;
  /** Null unless `mode` is `limited`. */
  limit: number | null;
  /** Null when the deployment sets no limit. */
  default_limit: number | null;
}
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

export interface SessionUserApiLike {
  id: string;
  agent_access?: { allowed?: boolean } | null;
}

export interface AuthOptions {
  signup_enabled: boolean;
  phone_signup_enabled: boolean;
  email_delivery: boolean;
  /** Whether verification mail shows a six-digit code that can be typed instead. */
  email_code?: boolean;
  require_email_verification: boolean;
  phone: { enabled: boolean; default_country_code: string; allowed_prefixes: string[] };
  turnstile_site_key: string;
  terms_url: string;
  terms_text: string;
  /** The deployment's own Terms files by locale; they replace the two above. */
  terms_by_locale?: Record<string, string>;
  setup_required: boolean;
  max_accounts_per_browser: number;
  sign_in_provider?: SignInProvider | null;
  /** Can be true while email sign-up is closed, since a provider sign-up mails nothing. */
  provider_signup_enabled?: boolean;
}

export interface SignInProvider {
  name: string;
}

type ProviderSignInOutcome = 'signed_in' | 'created' | 'linked';
interface ProviderSignInResult {
  outcome: ProviderSignInOutcome;
  /** Absent for `linked`, which keeps the session it had. */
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
  accounts: BrowserAccount[];
  max_accounts: number;
}
export interface SignupDetails {
  user_name?: string;
  use_case: string;
  accepted_tos: boolean;
  turnstile_token?: string;
}

async function publicJson<T>(path: string, init: RequestInit): Promise<T> {
  return jsonOrThrow<T>(
    await safeFetch(`${agentApiBase}/v1/auth/${path}`, {
      ...init,
      credentials: 'include',
      cache: 'no-store',
    }),
  );
}

export async function getAuthConfig(signal?: AbortSignal): Promise<AuthConfig> {
  const result = await publicJson<AuthConfig>('config', { signal });
  if (!result || typeof result.signup_enabled !== 'boolean')
    throw new APIError('invalid_auth_config', 'Cannot load sign-in options.');
  return result;
}

// Auth failures must not emit AUTH_EXPIRED_EVENT for a different, already open session.
const authPost = <T>(path: string, body: object) => publicJson<T>(path, jsonRequest('POST', body));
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

/** The provider's page. The server binds the trip to this browser with an HttpOnly cookie. */
export async function startProviderSignIn(): Promise<string> {
  const started = await authPost<{ authorization_url: string }>('provider/start', {
    accepted_tos: true,
  });
  return started.authorization_url;
}

export const finishProviderSignIn = (code: string, state: string) =>
  authPost<ProviderSignInResult>('provider/finish', { code, state });

export const getAuthOptions = (signal?: AbortSignal) =>
  publicJson<AuthOptions>('options', { signal });
export const listBrowserAccounts = (signal?: AbortSignal) =>
  publicJson<BrowserAccounts>('accounts', { signal });
export const removeBrowserAccount = (accountId: string) =>
  publicJson<BrowserAccounts>(`accounts/${encodeURIComponent(accountId)}`, { method: 'DELETE' });
/**
 * Any browser but the one that signed up, or one signed in to the account, is refused with
 * `verification_needs_password` until the password is sent too.
 */
export const verifyAccountEmail = (token: string, password?: string) =>
  authPost<{ ok: boolean }>(
    'verify-email',
    password === undefined ? { token } : { token, password },
  );
export const verifyAccountEmailCode = (email: string, code: string, password?: string) =>
  authPost<{ ok: boolean }>(
    'verify-email/code',
    password === undefined ? { email, code } : { email, code, password },
  );
export const resendVerification = (email: string) =>
  authPost<{ ok: boolean }>('resend-verification', { email });
export const forgotPassword = (email: string) =>
  authPost<{ ok: boolean }>('forgot-password', { email });
/** `reclaimed`: the reset took back an address accepted unproven at sign-up. */
export const resetPassword = (token: string, password: string) =>
  authPost<{ ok: boolean; reclaimed?: boolean }>('reset-password', { token, password });

export async function getWaitlist(signal?: AbortSignal): Promise<WaitlistEntry> {
  return getJson('/v1/waitlist', signal);
}
export async function submitApplication(purpose: string): Promise<WaitlistEntry> {
  return requestJson('/v1/waitlist', jsonRequest('POST', { purpose }));
}
export interface AccountFilters {
  accountStatus?: 'active' | 'suspended' | 'deleted' | '';
  q?: string;
  sort?: 'created' | 'last_login';
  team?: string;
}
export async function listAccounts(
  status: WaitlistStatus | '',
  offset: number,
  signal?: AbortSignal,
  filters: AccountFilters = {},
): Promise<{ accounts: AccountEntry[]; total: number; counts?: Record<string, number> }> {
  const path = withQuery('/v1/admin/accounts', {
    limit: 50,
    offset,
    status,
    account_status: filters.accountStatus,
    q: filters.q?.trim(),
    sort: filters.sort === 'created' ? undefined : filters.sort,
    team: filters.team,
  });
  return getJson(path, signal);
}
export async function updateAccount(
  account: AccountEntry,
  action: AccountAction,
  reason: string,
): Promise<AccountEntry> {
  return requestJson(
    `/v1/admin/accounts/${encodeURIComponent(account.id)}`,
    jsonRequest('PATCH', { action, reason, expected_version: account.waitlist.version }),
  );
}
