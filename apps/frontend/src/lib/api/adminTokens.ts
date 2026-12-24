import type { ApiSchemas } from './generated';
import { getJson, jsonRequest, requestJson } from './request';
import type { Sent } from './sent';

// These routes need an administrator's session or the recovery token: a named token cannot manage
// tokens.

const ROOT = '/admin/agent/admin-tokens';

/**
 * `read` leaves out accounts, account mail, admin tokens, pgAdmin, conversations and sandbox
 * trajectories. No scope reaches account administration, settings or admin tokens.
 */
export type AdminTokenScope = AdminToken['scope'];

export type AdminToken = Sent<ApiSchemas['AdminTokenEntry']>;

export type AdminTokenList = Sent<ApiSchemas['AdminTokenListResponse']>;

type AdminTokenCreate = ApiSchemas['AdminTokenCreateRequest'];

/** With its secret: the only answer that carries it. */
export type CreatedAdminToken = Sent<ApiSchemas['CreatedAdminTokenResponse']>;

export function listAdminTokens(signal?: AbortSignal): Promise<AdminTokenList> {
  return getJson<AdminTokenList>(ROOT, signal);
}

export async function createAdminToken(input: AdminTokenCreate): Promise<CreatedAdminToken> {
  return requestJson(ROOT, jsonRequest('POST', input));
}

export async function revokeAdminToken(id: string): Promise<AdminToken> {
  return requestJson(`${ROOT}/${encodeURIComponent(id)}/revoke`, { method: 'POST' });
}
