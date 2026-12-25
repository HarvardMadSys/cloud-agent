import type { ApiSchemas } from './generated';
import { requestJson, requestOk } from './request';
import { notifyKeptSignInsChanged } from '@/components/features/agents/composer/subscriptionSignInEvents';

/** Never the sign-in itself, which no route answers. */
export type KeptSignIn = ApiSchemas['KeptSignIn'];

const PATH = '/v1/agent/subscription-logins';

export async function listKeptSignIns(signal?: AbortSignal): Promise<KeptSignIn[]> {
  return (await requestJson<ApiSchemas['KeptSignInList']>(PATH, { signal })).kept;
}

/** Each chat that still holds it drops it when its agent next starts. */
export async function forgetKeptSignIn(runtime: string): Promise<void> {
  await requestOk(`${PATH}/${encodeURIComponent(runtime)}`, { method: 'DELETE' });
  notifyKeptSignInsChanged();
}
