import type { SessionUserApi } from '@/lib/api/session';

/** The documented identity fields alone, whatever else the answer holds. */
export function sessionIdentity(me: SessionUserApi): SessionUserApi {
  return {
    id: me.id,
    agent_access: me.agent_access,
    email: me.email,
    waitlist: me.waitlist,
    identity: me.identity,
    is_local_admin: me.is_local_admin,
  };
}

/** The account a `session/me` answer names, or null when it names none. */
export function parseSessionUser(value: unknown): SessionUserApi | null {
  const me = value as SessionUserApi | null | undefined;
  return typeof me?.id === 'string' && me.id ? sessionIdentity(me) : null;
}
