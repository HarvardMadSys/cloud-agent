import { getJson, jsonRequest, requestJson } from './request';

// These routes need an administrator's session or the recovery token: a named token cannot manage
// tokens.

const ROOT = '/admin/agent/admin-tokens';

/**
 * `read` leaves out accounts, account mail, admin tokens, pgAdmin, conversations and sandbox
 * trajectories. No scope reaches account administration, settings or admin tokens.
 */
export type AdminTokenScope = 'read' | 'deploy' | 'servers';

/**
 * `key_rotated`: made before the session secret was rotated. Null when the owner's access could not
 * be checked.
 */
type AdminTokenState = 'active' | 'expired' | 'revoked' | 'key_rotated' | 'owner_not_admin';

export interface AdminToken {
  id: string;
  name: string;
  purpose: string;
  scope: AdminTokenScope;
  owner: {
    account_id: string;
    label: string | null;
    deleted: boolean;
  };
  created_at: string;
  expires_at: string;
  revoked_at: string | null;
  last_used_at: string | null;
  last_used_ip: string | null;
  state: AdminTokenState | null;
}

export interface AdminTokenList {
  tokens: AdminToken[];
  default_expiry_days: number;
  max_expiry_days: number;
}

interface AdminTokenCreate {
  name: string;
  purpose: string;
  scope: AdminTokenScope;
  expires_in_days: number;
}

/** With its secret: the only answer that carries it. */
export interface CreatedAdminToken {
  token: AdminToken;
  secret: string;
}

export function listAdminTokens(signal?: AbortSignal): Promise<AdminTokenList> {
  return getJson<AdminTokenList>(ROOT, signal);
}

export async function createAdminToken(input: AdminTokenCreate): Promise<CreatedAdminToken> {
  return requestJson(ROOT, jsonRequest('POST', input));
}

export async function revokeAdminToken(id: string): Promise<AdminToken> {
  return requestJson(`${ROOT}/${encodeURIComponent(id)}/revoke`, { method: 'POST' });
}
