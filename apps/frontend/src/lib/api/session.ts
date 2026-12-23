import { agentApiBase } from '@/config/env';
import { fetchWithAuth, jsonOrThrow, safeFetch } from './client';
import { expectOk } from './request';
import type { AccountIdentity, WaitlistEntry } from './accounts';
import { APIError } from '@/lib/utils/errors';

export type AgentPermission = 'agent.use' | 'agent.admin';

export interface AgentAccessApi {
  allowed: boolean;
  permissions: AgentPermission[];
}

export interface SessionUserApi {
  id: string;
  email?: string;
  waitlist?: WaitlistEntry;
  agent_access?: AgentAccessApi;
  identity?: AccountIdentity;
  is_local_admin?: boolean;
}

/** Null when not signed in. `signal` ends a read that waits too long. */
export async function getSessionUser(signal?: AbortSignal): Promise<SessionUserApi | null> {
  const resp = await safeFetch(`${agentApiBase}/v1/session/me`, {
    credentials: 'include',
    cache: 'no-store',
    signal,
  });
  if (resp.status === 401) return null;
  try {
    const me = await jsonOrThrow<SessionUserApi>(resp);
    if (!me || typeof me.id !== 'string' || !me.id) {
      throw new APIError('invalid_session_response', 'Invalid session response', resp.status);
    }
    return me;
  } catch (error) {
    if (error instanceof SyntaxError) {
      throw new APIError('invalid_session_response', 'Invalid session response', resp.status);
    }
    throw error;
  }
}

/**
 * Only the server's answer ends the session: a failed request has left this browser signed in, so
 * it is reported. The server also refuses once the browser's active account is no longer the one
 * this tab shows.
 */
export async function endSession(): Promise<void> {
  await expectOk(await fetchWithAuth('/v1/session/logout', { method: 'POST' }));
}
