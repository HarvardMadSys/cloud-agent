import { getJson, jsonRequest, requestJson, withQuery } from './request';
import type { AccountEntry } from './accounts';
import type { ApiSchemas } from './generated';

const ACCOUNTS = '/v1/admin/accounts';
const MAIL = '/v1/admin/account-mail';
const accountPath = (accountId: string, suffix = '') =>
  `${ACCOUNTS}/${encodeURIComponent(accountId)}${suffix}`;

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

export type LoginEvent = ApiSchemas['LoginEventEntry'];

export const listLoginEvents = (accountId: string) =>
  getJson<ApiSchemas['LoginEventsResponse']>(accountPath(accountId, '/login-events'));
export const purgeLoginEvents = (target: { olderThanDays: number } | { accountId: string }) =>
  requestJson<ApiSchemas['PurgedResponse']>(
    withQuery(
      `${ACCOUNTS}/login-events`,
      'olderThanDays' in target
        ? { older_than_days: target.olderThanDays }
        : { account_id: target.accountId },
    ),
    { method: 'DELETE' },
  );
/** The server sends every field; the schema marks the ones with a default optional. */
export type ConnectedCredential = Required<ApiSchemas['ConnectedCredential']>;
export type CredentialKind = ConnectedCredential['kind'];

export const listAccountCredentials = (accountId: string, signal?: AbortSignal) =>
  getJson<{ credentials: ConnectedCredential[] }>(accountPath(accountId, '/credentials'), signal);
export type AccountImpact = ApiSchemas['AccountImpactResponse'];

export const getAccountImpact = (accountId: string, signal?: AbortSignal) =>
  getJson<AccountImpact>(accountPath(accountId, '/impact'), signal);

/** The accounts linked to the sign-in provider at one issuer, which changing it unlinks. */
export type ProviderLinks = ApiSchemas['ProviderLinksResponse'];

export const getProviderLinks = (issuer: string, signal?: AbortSignal) =>
  getJson<ProviderLinks>(withQuery(`${ACCOUNTS}/provider-links`, { issuer }), signal);

export type ErasureResult = ApiSchemas['EraseAccountResponse'];

export const eraseAccount = (accountId: string, confirm: string, signal?: AbortSignal) =>
  requestJson<ErasureResult>(
    accountPath(accountId, '/erase'),
    jsonRequest('POST', { confirm }, signal),
  );

export type OwnedTeam = ApiSchemas['OwnedTeamEntry'];

export const listOwnedTeams = (accountId: string, signal?: AbortSignal) =>
  getJson<ApiSchemas['OwnedTeamsResponse']>(accountPath(accountId, '/teams'), signal);
export const transferOwnedTeam = (accountId: string, teamId: string, userId: string) =>
  requestJson<ApiSchemas['OwnedTeamsResponse']>(
    accountPath(accountId, `/teams/${encodeURIComponent(teamId)}/transfer`),
    jsonRequest('POST', { user_id: userId }),
  );

type SignupDomain = ApiSchemas['SignupDomainEntry'];
/** The server's setting allows only these two policies. */
export type SignupDomains = Omit<ApiSchemas['SignupDomainsResponse'], 'approval_policy'> & {
  approval_policy: 'manual' | 'domains';
};

export const listSignupDomains = () => getJson<SignupDomains>(`${ACCOUNTS}/signup-domains`);
export const addSignupDomain = (domain: string) =>
  requestJson<SignupDomains>(`${ACCOUNTS}/signup-domains`, jsonRequest('POST', { domain }));
export const removeSignupDomain = (row: SignupDomain) =>
  requestJson<SignupDomains>(
    `${ACCOUNTS}/signup-domains/${encodeURIComponent(row.domain)}?wildcard=${row.is_wildcard}`,
    { method: 'DELETE' },
  );

/** The compose form sends every field. */
export type MailMessage = Required<ApiSchemas['BroadcastPreviewRequest']>;
export type MailPreview = ApiSchemas['BroadcastPreviewResponse'];
export type MailEntry = ApiSchemas['BroadcastEntry'];
export type MailRecipient = ApiSchemas['BroadcastRecipientEntry'];

export const previewMail = (message: MailMessage) =>
  requestJson<MailPreview>(`${MAIL}/preview`, jsonRequest('POST', message));
export const testMail = (message: MailMessage) =>
  requestJson<{ ok: boolean }>(`${MAIL}/test`, jsonRequest('POST', message));
export const createMail = (message: MailMessage, scheduledAt: string | null) =>
  requestJson<MailEntry>(MAIL, jsonRequest('POST', { ...message, scheduled_at: scheduledAt }));
export const MAIL_PAGE = 50;
export const RECIPIENT_PAGE = 100;
export const listMail = (offset = 0) =>
  getJson<ApiSchemas['BroadcastsResponse']>(`${MAIL}?limit=${MAIL_PAGE}&offset=${offset}`);
export const mailDetail = (id: string, offset = 0, signal?: AbortSignal) =>
  getJson<ApiSchemas['BroadcastDetailResponse']>(
    `${MAIL}/${encodeURIComponent(id)}?limit=${RECIPIENT_PAGE}&offset=${offset}`,
    signal,
  );
export const cancelMail = (id: string) =>
  requestJson<{ ok: boolean }>(`${MAIL}/${encodeURIComponent(id)}`, { method: 'DELETE' });
