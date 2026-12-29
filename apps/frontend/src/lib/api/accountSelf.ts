import type { ApiSchemas } from './generated';
import { getJson, jsonRequest, requestJson } from './request';
import type { AccountIdentity } from './accounts';

const send = <T>(method: 'POST' | 'PUT' | 'DELETE', path: string, body: object): Promise<T> =>
  requestJson(`/v1/auth/account${path}`, jsonRequest(method, body));

/** The current password, or a code sent to the verified phone. The form never holds null. */
export type OwnerProof = { [K in keyof ApiSchemas['RemovePhoneRequest']]?: string };

export async function getOwnAccount(): Promise<AccountIdentity> {
  return getJson('/v1/auth/account');
}
export const changePassword = (details: {
  old_password?: string;
  phone_code?: string;
  new_password: string;
}) => send<{ ok: boolean }>('POST', '/password', details);
export const requestEmailBind = (email: string, proof: OwnerProof) =>
  send<{ email: string; email_verified: boolean }>('POST', '/email', { email, ...proof });
export const bindPhone = (phone: string, code: string, proof: OwnerProof) =>
  send<AccountIdentity>('POST', '/phone', { phone, code, ...proof });
export const removePhone = (proof: OwnerProof) => send<AccountIdentity>('DELETE', '/phone', proof);
export const deleteOwnAccount = (confirm: string, proof: OwnerProof) =>
  send<{ ok: boolean }>('POST', '/delete', { confirm, ...proof });
export const saveAccountLocale = (locale: string, chosenAt?: string) =>
  send<{ locale: string | null; chosen_at: string | null }>('PUT', '/locale', {
    locale,
    ...(chosenAt ? { chosen_at: chosenAt } : {}),
  });

export async function startProviderLink(proof: OwnerProof): Promise<string> {
  const started = await requestJson<{ authorization_url: string }>(
    '/v1/auth/provider/link',
    jsonRequest('POST', { password: proof.password, phone_code: proof.phone_code }),
  );
  return started.authorization_url;
}

/** Whether the linked provider account serves this account's models. */
export type ProviderModels = ApiSchemas['ProviderAccountResponse']['models'];

export const getProviderModels = async (signal?: AbortSignal): Promise<ProviderModels> =>
  (await getJson<ApiSchemas['ProviderAccountResponse']>('/v1/auth/provider/account', signal))
    .models;

/** Where the owner opens the account at the provider that their models use. */
export async function openProviderAccount(proof: OwnerProof): Promise<string> {
  const opened = await requestJson<ApiSchemas['ProviderRedirectResponse']>(
    '/v1/auth/provider/open',
    jsonRequest('POST', { password: proof.password, phone_code: proof.phone_code }),
  );
  return opened.authorization_url;
}

export const unlinkProvider = (proof: OwnerProof) =>
  send<AccountIdentity>('DELETE', '/provider', proof);
