// Local account administration: /v1/admin/accounts and /v1/admin/account-mail.
// Adapted from HybridInference's admin users, signup-domains, login-events and
// broadcast-email calls, over this service's own routes.
import { agentApiBase } from '@/config/env';
import { fetchWithAuth, jsonOrThrow } from './client';
import type { AccountEntry, WaitlistStatus } from './accounts';

async function admin<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = init.body ? { 'Content-Type': 'application/json' } : undefined;
  return jsonOrThrow<T>(
    await fetchWithAuth(agentApiBase, path, { cache: 'no-store', ...init, headers }),
  );
}

export type AccountStatus = 'active' | 'suspended' | 'deleted';
/** One account as the People list shows it, for its own page; 404 for an id no account has. */
export const getAccount = (accountId: string, signal?: AbortSignal) =>
  admin<AccountEntry>(`/v1/admin/accounts/${encodeURIComponent(accountId)}`, { signal });
export const saveAccountNotes = (
  account: AccountEntry,
  notes: { admin_note?: string; suspension_message?: string },
) =>
  admin<AccountEntry>(`/v1/admin/accounts/${encodeURIComponent(account.id)}/notes`, {
    method: 'PATCH',
    body: JSON.stringify({ ...notes, expected_version: account.waitlist.version }),
  });

/** The account's own cap on running turns, or `default` to follow the deployment's. */
export const saveRunningTurns = (
  account: AccountEntry,
  cap: { mode: 'default' | 'unlimited' } | { mode: 'limited'; limit: number },
) =>
  admin<AccountEntry>(`/v1/admin/accounts/${encodeURIComponent(account.id)}/running-turns`, {
    method: 'PATCH',
    body: JSON.stringify({ ...cap, expected_version: account.waitlist.version }),
  });

export interface LoginEvent {
  method: string;
  outcome: 'success' | 'failure';
  failure_reason: string | null;
  ip: string;
  user_agent: string | null;
  created_at: string;
}
export const listLoginEvents = (accountId: string, signal?: AbortSignal) =>
  admin<{ events: LoginEvent[] }>(
    `/v1/admin/accounts/${encodeURIComponent(accountId)}/login-events`,
    { signal },
  );
export function purgeLoginEvents(target: { olderThanDays: number } | { accountId: string }) {
  const params = new URLSearchParams(
    'olderThanDays' in target
      ? { older_than_days: String(target.olderThanDays) }
      : { account_id: target.accountId },
  );
  return admin<{ deleted: number }>(`/v1/admin/accounts/login-events?${params}`, {
    method: 'DELETE',
  });
}
export type CredentialKind =
  | 'model_key'
  | 'kept_sign_in'
  | 'github'
  | 'gitlab'
  | 'mcp'
  | 'ssh_server';
/** One thing an account connected that holds a credential; never the credential. */
export interface ConnectedCredential {
  kind: CredentialKind;
  id: string;
  /** What the account calls it, the agent of a kept sign-in, or the GitHub or GitLab user. */
  name: string;
  /** Where it is used: a Base URL, a vendor account, a profile, an MCP URL, `user@host:port`. */
  provider: string | null;
  /** What tells it apart without being it: an MCP key's hint or account, an SSH fingerprint. */
  identifier: string | null;
  enabled: boolean;
  /** When it was added; for a kept sign-in, when its current copy was stored. */
  added_at: string | null;
  /** The newest run on a model key or a kept sign-in; null where nothing records use. */
  last_used_at: string | null;
}
export const listAccountCredentials = (accountId: string, signal?: AbortSignal) =>
  admin<{ credentials: ConnectedCredential[] }>(
    `/v1/admin/accounts/${encodeURIComponent(accountId)}/credentials`,
    { signal },
  );
/**
 * What withdrawing access, suspending, closing or erasing the account would
 * reach, counted when the confirmation opens. Nothing is changed by the read.
 */
export interface AccountImpact {
  /** What ending its access stops. */
  running_turns: number;
  queued_turns: number;
  waiting_messages: number;
  active_goals: number;
  /** Running sandboxes whose every chat is the account's; their agents and terminals close. */
  live_sandboxes: number;
  resident_chats: number;
  environment_runs: number;
  environment_actions: number;
  /** Live sign-ins; suspending and closing end them, withdrawing access does not. */
  sessions: number;
  teams_alone: number;
  teams_shared: number;
  /** What erasure waits for and settles. */
  sandboxes: number;
  unsettled_environment_runs: number;
  retained_archives: number;
  team_environments: number;
  termination_open: boolean;
}
export const getAccountImpact = (accountId: string, signal?: AbortSignal) =>
  admin<AccountImpact>(`/v1/admin/accounts/${encodeURIComponent(accountId)}/impact`, { signal });

/** The accounts linked to the sign-in provider at one issuer, which changing it unlinks. */
export interface ProviderLinks {
  issuer: string;
  accounts: number;
  administrators: number;
  /** Accounts with no other way to sign in. */
  provider_only: number;
  /** The administrator asking is one of them. */
  includes_you: boolean;
}
export const getProviderLinks = (issuer: string, signal?: AbortSignal) =>
  admin<ProviderLinks>(
    `/v1/admin/accounts/provider-links?${new URLSearchParams({ issuer }).toString()}`,
    { signal },
  );

export interface ErasureResult {
  account: AccountEntry;
  deleted: Record<string, number>;
  retained_archives: string[];
  /** Teams it owned alone, deleted with it. */
  deleted_teams?: string[];
  /** Team environments it made, kept for their team under the team's owner. */
  handed_environments?: string[];
}
export const eraseAccount = (accountId: string, confirm: string) =>
  admin<ErasureResult>(`/v1/admin/accounts/${encodeURIComponent(accountId)}/erase`, {
    method: 'POST',
    body: JSON.stringify({ confirm }),
  });

export interface OwnedTeam {
  id: string;
  name: string;
  revision: number;
  members: { user_id: string; role: string; label: string | null }[];
}
export const listOwnedTeams = (accountId: string, signal?: AbortSignal) =>
  admin<{ teams: OwnedTeam[] }>(`/v1/admin/accounts/${encodeURIComponent(accountId)}/teams`, {
    signal,
  });
export const transferOwnedTeam = (accountId: string, teamId: string, userId: string) =>
  admin<{ teams: OwnedTeam[] }>(
    `/v1/admin/accounts/${encodeURIComponent(accountId)}/teams/${encodeURIComponent(teamId)}/transfer`,
    { method: 'POST', body: JSON.stringify({ user_id: userId }) },
  );

interface SignupDomain {
  domain: string;
  is_wildcard: boolean;
  created_at: string;
  created_by: string;
}
export interface SignupDomains {
  domains: SignupDomain[];
  approval_policy: 'manual' | 'domains';
}
export const listSignupDomains = (signal?: AbortSignal) =>
  admin<SignupDomains>('/v1/admin/accounts/signup-domains', { signal });
export const addSignupDomain = (domain: string) =>
  admin<SignupDomains>('/v1/admin/accounts/signup-domains', {
    method: 'POST',
    body: JSON.stringify({ domain }),
  });
export const removeSignupDomain = (row: SignupDomain) =>
  admin<SignupDomains>(
    `/v1/admin/accounts/signup-domains/${encodeURIComponent(row.domain)}?wildcard=${row.is_wildcard}`,
    { method: 'DELETE' },
  );

export interface MailMessage {
  template_key: 'maintenance' | 'announcement' | null;
  template_vars: Record<string, string>;
  subject: string;
  body_markdown: string;
  target_statuses: AccountStatus[];
  target_admissions: WaitlistStatus[];
}
export interface MailPreview {
  recipient_count: number;
  subject: string;
  html: string;
  text: string;
  /** Why the selected mail transport would refuse it; sending is refused too. */
  delivery_problem?: string | null;
}
export interface MailEntry {
  id: string;
  subject: string;
  status: 'scheduled' | 'sending' | 'sent' | 'failed' | 'cancelled';
  recipient_count: number;
  scheduled_at: string | null;
  sent_at: string | null;
  created_by: string;
  created_at: string;
  template_key: string | null;
  target_statuses: string[];
  target_admissions: string[];
}
export interface MailRecipient {
  account_id: string;
  email: string;
  status: 'pending' | 'sent' | 'failed' | 'skipped';
  error: string | null;
  sent_at: string | null;
}
export const previewMail = (message: MailMessage) =>
  admin<MailPreview>('/v1/admin/account-mail/preview', {
    method: 'POST',
    body: JSON.stringify(message),
  });
export const testMail = (message: MailMessage) =>
  admin<{ ok: boolean }>('/v1/admin/account-mail/test', {
    method: 'POST',
    body: JSON.stringify(message),
  });
export const createMail = (message: MailMessage, scheduledAt: string | null) =>
  admin<MailEntry>('/v1/admin/account-mail', {
    method: 'POST',
    body: JSON.stringify({ ...message, scheduled_at: scheduledAt }),
  });
/** Messages per page, and recipients per page, as the API's defaults. */
export const MAIL_PAGE = 50;
export const RECIPIENT_PAGE = 100;
export const listMail = (offset = 0, signal?: AbortSignal) =>
  admin<{ broadcasts: MailEntry[]; total: number }>(
    `/v1/admin/account-mail?limit=${MAIL_PAGE}&offset=${offset}`,
    { signal },
  );
export const mailDetail = (id: string, offset = 0, signal?: AbortSignal) =>
  admin<{ broadcast: MailEntry; recipients: MailRecipient[]; total_recipients: number }>(
    `/v1/admin/account-mail/${encodeURIComponent(id)}?limit=${RECIPIENT_PAGE}&offset=${offset}`,
    { signal },
  );
export const cancelMail = (id: string) =>
  admin<{ ok: boolean }>(`/v1/admin/account-mail/${encodeURIComponent(id)}`, { method: 'DELETE' });
