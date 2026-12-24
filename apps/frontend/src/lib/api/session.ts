import { agentApiBase } from '@/config/env';
import { fetchWithAuth, jsonOrThrow, safeFetch } from './client';
import { expectOk } from './request';
import type { ApiSchemas } from './generated';
import { APIError } from '@/lib/utils/errors';

export type AgentAccessApi = ApiSchemas['AgentAccess'];
export type AgentPermission = AgentAccessApi['permissions'][number];
/** Only `id` is checked on a read, so a response that lacks `agent_access` grants nothing. */
export type SessionUserApi = Omit<ApiSchemas['SessionUserResponse'], 'agent_access'> & {
  agent_access?: AgentAccessApi;
};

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
