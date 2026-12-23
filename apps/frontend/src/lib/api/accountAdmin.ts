import { getJson, jsonRequest, requestJson, withQuery } from './request';
import type { AccountEntry, WaitlistStatus } from './accounts';

const ACCOUNTS = '/v1/admin/accounts';
const MAIL = '/v1/admin/account-mail';
const accountPath = (accountId: string, suffix = '') =>
  `${ACCOUNTS}/${encodeURIComponent(accountId)}${suffix}`;

export type AccountStatus = 'active' | 'suspended' | 'deleted';
export const getAccount = (accountId: string, signal?: AbortSignal) =>
  getJson<AccountEntry>(accountPath(accountId), signal);
export const saveAccountNotes = (
  account: AccountEntry,
  notes: { admin_note?: string; suspension_message?: string },
) =>
  requestJson<AccountEntry>(
    accountPath(account.id, '/notes'),
    jsonRequest('PATCH', { ...notes, expected_version: account.waitlist.version }),
  );

export const saveRunningTurns = (
  account: AccountEntry,
  cap: { mode: 'default' | 'unlimited' } | { mode: 'limited'; limit: number },
) =>
  requestJson<AccountEntry>(
    accountPath(account.id, '/running-turns'),
    jsonRequest('PATCH', { ...cap, expected_version: account.waitlist.version }),
  );

export interface LoginEvent {
  method: string;
  outcome: 'success' | 'failure';
  failure_reason: string | null;
  ip: string;
  created_at: string;
}
export const listLoginEvents = (accountId: string) =>
  getJson<{ events: LoginEvent[] }>(accountPath(accountId, '/login-events'));
export const purgeLoginEvents = (target: { olderThanDays: number } | { accountId: string }) =>
  requestJson<{ deleted: number }>(
    withQuery(
      `${ACCOUNTS}/login-events`,
      'olderThanDays' in target
        ? { older_than_days: target.olderThanDays }
        : { account_id: target.accountId },
    ),
    { method: 'DELETE' },
  );
export type CredentialKind =
  | 'model_key'
  | 'kept_sign_in'
  | 'github'
  | 'gitlab'
  | 'mcp'
  | 'ssh_server';
export interface ConnectedCredential {
  kind: CredentialKind;
  id: string;
  name: string;
  /** A Base URL, a vendor account, a profile, an MCP URL or `user@host:port`. */
  provider: string | null;
  /** What tells it apart without being it: an MCP key's hint, an SSH fingerprint. */
  identifier: string | null;
  enabled: boolean;
  added_at: string | null;
  last_used_at: string | null;
}
export const listAccountCredentials = (accountId: string, signal?: AbortSignal) =>
  getJson<{ credentials: ConnectedCredential[] }>(accountPath(accountId, '/credentials'), signal);
export interface AccountImpact {
  running_turns: number;
  queued_turns: number;
  waiting_messages: number;
  active_goals: number;
  /** Running sandboxes whose every chat is the account's. */
  live_sandboxes: number;
  resident_chats: number;
  environment_runs: number;
  environment_actions: number;
  sessions: number;
  teams_alone: number;
  teams_shared: number;
  sandboxes: number;
  unsettled_environment_runs: number;
  retained_archives: number;
  retained_snapshots: number;
  team_environments: number;
  termination_open: boolean;
}
export const getAccountImpact = (accountId: string, signal?: AbortSignal) =>
  getJson<AccountImpact>(accountPath(accountId, '/impact'), signal);

/** The accounts linked to the sign-in provider at one issuer, which changing it unlinks. */
export interface ProviderLinks {
  accounts: number;
  administrators: number;
  provider_only: number;
  includes_you: boolean;
}
export const getProviderLinks = (issuer: string, signal?: AbortSignal) =>
  getJson<ProviderLinks>(withQuery(`${ACCOUNTS}/provider-links`, { issuer }), signal);

export interface ErasureResult {
  account: AccountEntry;
  deleted: Record<string, number>;
  retained_archives: string[];
  /** Its environment snapshots' object keys. */
  retained_snapshots: string[];
  deleted_teams?: string[];
  /** Team environments it made, kept for their team under the team's owner. */
  handed_environments?: string[];
}
export const eraseAccount = (accountId: string, confirm: string) =>
  requestJson<ErasureResult>(accountPath(accountId, '/erase'), jsonRequest('POST', { confirm }));

export interface OwnedTeam {
  id: string;
  name: string;
  revision: number;
  members: { user_id: string; role: string; label: string | null }[];
  /** Other active members, whose account may not use Agent now. */
  ineligible_members: number;
}
export const listOwnedTeams = (accountId: string, signal?: AbortSignal) =>
  getJson<{ teams: OwnedTeam[] }>(accountPath(accountId, '/teams'), signal);
export const transferOwnedTeam = (accountId: string, teamId: string, userId: string) =>
  requestJson<{ teams: OwnedTeam[] }>(
    accountPath(accountId, `/teams/${encodeURIComponent(teamId)}/transfer`),
    jsonRequest('POST', { user_id: userId }),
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
export const listSignupDomains = () => getJson<SignupDomains>(`${ACCOUNTS}/signup-domains`);
export const addSignupDomain = (domain: string) =>
  requestJson<SignupDomains>(`${ACCOUNTS}/signup-domains`, jsonRequest('POST', { domain }));
export const removeSignupDomain = (row: SignupDomain) =>
  requestJson<SignupDomains>(
    `${ACCOUNTS}/signup-domains/${encodeURIComponent(row.domain)}?wildcard=${row.is_wildcard}`,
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
  /** Why the selected mail transport would refuse it. */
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
}
export const previewMail = (message: MailMessage) =>
  requestJson<MailPreview>(`${MAIL}/preview`, jsonRequest('POST', message));
export const testMail = (message: MailMessage) =>
  requestJson<{ ok: boolean }>(`${MAIL}/test`, jsonRequest('POST', message));
export const createMail = (message: MailMessage, scheduledAt: string | null) =>
  requestJson<MailEntry>(MAIL, jsonRequest('POST', { ...message, scheduled_at: scheduledAt }));
export const MAIL_PAGE = 50;
export const RECIPIENT_PAGE = 100;
export const listMail = (offset = 0) =>
  getJson<{ broadcasts: MailEntry[]; total: number }>(
    `${MAIL}?limit=${MAIL_PAGE}&offset=${offset}`,
  );
export const mailDetail = (id: string, offset = 0, signal?: AbortSignal) =>
  getJson<{ broadcast: MailEntry; recipients: MailRecipient[]; total_recipients: number }>(
    `${MAIL}/${encodeURIComponent(id)}?limit=${RECIPIENT_PAGE}&offset=${offset}`,
    signal,
  );
export const cancelMail = (id: string) =>
  requestJson<{ ok: boolean }>(`${MAIL}/${encodeURIComponent(id)}`, { method: 'DELETE' });
