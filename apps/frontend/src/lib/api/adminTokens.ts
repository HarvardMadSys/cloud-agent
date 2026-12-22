import { config } from '@/config/env';

import { fetchWithAuth, jsonOrThrow } from './client';
import { getJson, jsonRequest } from './request';

// Named admin tokens, as Admin → Settings → Admin tokens manages them.
//
// A named admin token is for automation that calls the admin API. Each has a
// name, an owner (the administrator who created it), a purpose, a scope and an
// expiry, and the Audit log names it with its owner. Its secret is shown once,
// in the answer that creates it; the server keeps only a hash. The routes here
// need an administrator's session (or the deployment's recovery token): a
// named token cannot manage tokens.

const ROOT = '/admin/agent/admin-tokens';

/**
 * What a token may do. `read`: read the admin API, except accounts, account
 * mail, admin tokens, pgAdmin, conversations and sandbox trajectories.
 * `deploy`: read, and pause and resume new work on a server. `servers`: read,
 * and manage servers. No scope reaches account administration, settings or
 * admin tokens.
 */
export type AdminTokenScope = 'read' | 'deploy' | 'servers';

/**
 * `active` works; `expired` and `revoked` are refused; `key_rotated` is refused
 * because it was made before the deployment's session secret was rotated;
 * `owner_not_admin` is refused while its owner holds no administrator access.
 * `null` for a state the server could not read: the owner's access could not
 * be checked.
 */
export type AdminTokenState = 'active' | 'expired' | 'revoked' | 'key_rotated' | 'owner_not_admin';

export interface AdminToken {
  id: string;
  name: string;
  purpose: string;
  scope: AdminTokenScope;
  owner: {
    account_id: string;
    /** The owner's name as Admin → Users shows it, or null without one. */
    label: string | null;
    deleted: boolean;
  };
  created_at: string;
  /** Who created it, as the audit trail records actors: `admin:<id>` or `admin-token`. */
  created_by: string;
  expires_at: string;
  revoked_at: string | null;
  revoked_by: string | null;
  last_used_at: string | null;
  /** The address of the last use, best effort. */
  last_used_ip: string | null;
  state: AdminTokenState | null;
}

export interface AdminTokenList {
  tokens: AdminToken[];
  /** What a new token's expiry defaults to, and the longest it may be, in days. */
  default_expiry_days: number;
  max_expiry_days: number;
}

export interface AdminTokenCreate {
  name: string;
  purpose: string;
  scope: AdminTokenScope;
  expires_in_days: number;
}

/** A new token, with its secret: the only answer that carries it. */
export interface CreatedAdminToken {
  token: AdminToken;
  secret: string;
}

export function listAdminTokens(signal?: AbortSignal): Promise<AdminTokenList> {
  return getJson<AdminTokenList>(ROOT, signal);
}

/** Create a token owned by the administrator signed in. */
export async function createAdminToken(input: AdminTokenCreate): Promise<CreatedAdminToken> {
  return jsonOrThrow(await fetchWithAuth(config.apiBase, ROOT, jsonRequest('POST', input)));
}

/** Revoke a token: the next request that presents it is refused. Revoking twice changes nothing. */
export async function revokeAdminToken(id: string): Promise<AdminToken> {
  return jsonOrThrow(
    await fetchWithAuth(config.apiBase, `${ROOT}/${encodeURIComponent(id)}/revoke`, {
      method: 'POST',
    }),
  );
}
