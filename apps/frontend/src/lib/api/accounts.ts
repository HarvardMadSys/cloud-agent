import { agentApiBase } from '@/config/env';
import { jsonOrThrow, safeFetch } from './client';
import { getJson, jsonRequest, requestJson, withQuery } from './request';
import { APIError } from '@/lib/utils/errors';
import type { ApiSchemas } from './generated';
import type { SessionUserApi } from './session';

export type AuthConfig = ApiSchemas['AuthConfigResponse'];
export type WaitlistEntry = ApiSchemas['WaitlistEntry'];
export type WaitlistStatus = WaitlistEntry['status'];
export type AccountIdentity = ApiSchemas['AccountIdentity'];
export type AccountEntry = ApiSchemas['AccountEntry'];
export type RunningTurns = ApiSchemas['AccountRunningTurns'];
/** `default`: the deployment's cap applies; the others are the account's own and replace it. */
export type RunningTurnsMode = RunningTurns['mode'];
export type AccountTeam = ApiSchemas['AccountTeam'];
export type AccountAction = ApiSchemas['AccountActionRequest']['action'];

export interface SessionUserApiLike {
  id: string;
  agent_access?: { allowed?: boolean } | null;
}

type AuthOptionsSchema = ApiSchemas['AuthOptionsResponse'];
/** The server sends every field; these are read without a fallback. */
export type AuthOptions = Omit<AuthOptionsSchema, 'phone'> &
  Required<
    Pick<
      AuthOptionsSchema,
      | 'phone_signup_enabled'
      | 'email_delivery'
      | 'require_email_verification'
      | 'turnstile_site_key'
      | 'terms_url'
      | 'terms_text'
      | 'setup_required'
      | 'max_accounts_per_browser'
    >
  > & { phone: Required<ApiSchemas['PhoneAuthConfig']> };

export type SignInProvider = ApiSchemas['SignInProviderOffer'];

/** `session` is read as `/v1/session/me` is; absent for `linked`, which keeps the one it had. */
type ProviderSignInResult = Omit<ApiSchemas['ProviderFinishResponse'], 'session'> & {
  session?: SessionUserApi | null;
};

export type PhonePurpose = ApiSchemas['PhoneCodeRequest']['purpose'];
export type BrowserAccounts = ApiSchemas['BrowserAccountsResponse'];
/** Sign-up here always submits the application, and answers the terms. */
export type SignupDetails = Omit<
  ApiSchemas['SignupRequest'],
  'email' | 'password' | 'use_case' | 'accepted_tos'
> & { use_case: string; accepted_tos: boolean };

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
export const signupPhone = (details: ApiSchemas['PhoneSignupRequest']) =>
  authPost<{ ok: boolean; requires_approval: boolean }>('phone/signup', details);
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
  /** How many at most. */
  limit?: number;
  accountStatus?: 'active' | 'suspended' | 'deleted' | '';
  q?: string;
  sort?: 'created' | 'last_login';
  team?: string;
  /** Only administrators, or only the others. */
  admin?: boolean;
}
export async function listAccounts(
  status: WaitlistStatus | '',
  offset: number,
  signal?: AbortSignal,
  filters: AccountFilters = {},
): Promise<ApiSchemas['AdminAccountsResponse']> {
  const path = withQuery('/v1/admin/accounts', {
    limit: filters.limit ?? 50,
    offset,
    status,
    account_status: filters.accountStatus,
    q: filters.q?.trim(),
    sort: filters.sort === 'created' ? undefined : filters.sort,
    team: filters.team,
    admin: filters.admin,
  });
  return getJson(path, signal);
}
/** Who the setting names and is no administrator yet, and how many addresses no account has. */
export const listListedAdministrators = (
  signal?: AbortSignal,
): Promise<ApiSchemas['ListedAdministratorsResponse']> =>
  getJson('/v1/admin/accounts/listed-administrators', signal);
export async function updateAccount(
  account: AccountEntry,
  action: AccountAction,
  reason: string,
  signal?: AbortSignal,
): Promise<AccountEntry> {
  return requestJson(
    `/v1/admin/accounts/${encodeURIComponent(account.id)}`,
    jsonRequest('PATCH', { action, reason, expected_version: account.waitlist.version }, signal),
  );
}
