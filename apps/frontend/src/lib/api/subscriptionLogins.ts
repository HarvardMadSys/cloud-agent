import type { ApiSchemas } from './generated';
import { requestJson, requestOk } from './request';
import { notifyKeptSignInsChanged } from '@/components/features/agents/composer/subscriptionSignInEvents';

/** Never the sign-in itself, which no route answers. */
export type KeptSignIn = ApiSchemas['KeptSignIn'];

// An optional extension to the kept-login response. Older servers omit snapshots entirely.
export interface SubscriptionQuotaWindow {
  id: string;
  label: string;
  resets_at: string | null;
  status: 'allowed' | 'warning' | 'rejected';
  used_percent: number | null;
}
export type SubscriptionQuotaStatus = SubscriptionQuotaWindow['status'];
export interface SubscriptionSnapshot {
  account_label: string | null;
  plan_tier: string | null;
  runtime: string;
  updated_at: string;
  windows: SubscriptionQuotaWindow[];
}

type LoginResponse = ApiSchemas['KeptSignInList'] & { snapshots?: SubscriptionSnapshot[] };

export interface SubscriptionState {
  kept: KeptSignIn[];
  snapshots: SubscriptionSnapshot[];
}

const PATH = '/v1/agent/subscription-logins';

export async function getSubscriptionState(signal?: AbortSignal): Promise<SubscriptionState> {
  const response = await requestJson<LoginResponse>(PATH, { signal });
  return {
    kept: response.kept ?? [],
    snapshots: response.snapshots ?? [],
  };
}

/** Each chat that still holds it drops it when its agent next starts. */
export async function forgetKeptSignIn(runtime: string): Promise<void> {
  await requestOk(`${PATH}/${encodeURIComponent(runtime)}`, { method: 'DELETE' });
  notifyKeptSignInsChanged();
}
