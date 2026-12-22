import { requestJson, requestOk } from './request';

/** Never the sign-in itself, which no route answers. */
export interface KeptSignIn {
  runtime: string;
  agent: string;
  account: string;
}

const PATH = '/v1/agent/subscription-logins';

export async function listKeptSignIns(signal?: AbortSignal): Promise<KeptSignIn[]> {
  return (await requestJson<{ kept: KeptSignIn[] }>(PATH, { signal })).kept;
}

/** Each chat that still holds it drops it when its agent next starts. */
export async function forgetKeptSignIn(runtime: string): Promise<void> {
  await requestOk(`${PATH}/${encodeURIComponent(runtime)}`, { method: 'DELETE' });
}
