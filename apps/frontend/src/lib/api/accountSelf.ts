// The signed-in local account's own changes: /v1/auth/account/*.
// Adapted from HybridInference's settings calls (change-password, email/bind,
// phone/bind, delete-account, preferences/locale). Each sensitive change is
// proven again as the account signs in: its password, or a code sent to its
// verified phone when it has none. Adding or removing a way to sign in (a
// phone number, the provider link) is such a change too.
import { agentApiBase } from '@/config/env';
import { fetchWithAuth, jsonOrThrow } from './client';
import type { AccountIdentity } from './accounts';

async function send<T>(method: 'POST' | 'PUT' | 'DELETE', path: string, body: object): Promise<T> {
  return jsonOrThrow<T>(
    await fetchWithAuth(agentApiBase, `/v1/auth/account${path}`, {
      method,
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  );
}

/** A proof of the owner: the current password, or a code sent to the verified phone. */
export interface OwnerProof {
  password?: string;
  phone_code?: string;
}

export async function getOwnAccount(signal?: AbortSignal): Promise<AccountIdentity> {
  return jsonOrThrow<AccountIdentity>(
    await fetchWithAuth(agentApiBase, '/v1/auth/account', { cache: 'no-store', signal }),
  );
}
export const changePassword = (details: {
  old_password?: string;
  phone_code?: string;
  new_password: string;
}) => send<{ ok: boolean }>('POST', '/password', details);
export const requestEmailBind = (email: string, proof: OwnerProof) =>
  send<{ email: string; email_verified: boolean }>('POST', '/email', { email, ...proof });
/**
 * Bind a number its `bind` code proves, confirmed by the owner: the number
 * itself has no code to give for that until it is bound.
 */
export const bindPhone = (phone: string, code: string, proof: OwnerProof) =>
  send<AccountIdentity>('POST', '/phone', { phone, code, ...proof });
/** Remove the number: refused while it is this account's only way to sign in. */
export const removePhone = (proof: OwnerProof) => send<AccountIdentity>('DELETE', '/phone', proof);
export const deleteOwnAccount = (confirm: string, proof: OwnerProof) =>
  send<{ ok: boolean }>('POST', '/delete', { confirm, ...proof });
export const saveAccountLocale = (locale: string, chosenAt?: string) =>
  send<{ locale: string | null; chosen_at: string | null }>('PUT', '/locale', {
    locale,
    ...(chosenAt ? { chosen_at: chosenAt } : {}),
  });

/**
 * Where to send the browser to link an account at the deployment's sign-in
 * provider to this one, proven as for any change of how it signs in. The trip
 * is bound to the account that starts it.
 */
export async function startProviderLink(proof: OwnerProof): Promise<string> {
  const started = await jsonOrThrow<{ authorization_url: string }>(
    await fetchWithAuth(agentApiBase, '/v1/auth/provider/link', {
      method: 'POST',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password: proof.password, phone_code: proof.phone_code }),
    }),
  );
  return started.authorization_url;
}

/** Unlink the provider's account: refused while it is this account's only way to sign in. */
export const unlinkProvider = (proof: OwnerProof) =>
  send<AccountIdentity>('DELETE', '/provider', proof);
