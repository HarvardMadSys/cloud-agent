import { afterEach, expect, it, vi } from 'vitest';

import * as client from './client';
import { getSubscriptionState, type SubscriptionSnapshot } from './subscriptionLogins';

const kept = [{ runtime: 'codex', agent: 'Codex', account: 'ChatGPT' }];

afterEach(() => {
  vi.restoreAllMocks();
});

it('keeps sign-ins when the server has no quota snapshots', async () => {
  const read = vi.spyOn(client, 'fetchWithAuth').mockResolvedValue(Response.json({ kept }));
  const signal = new AbortController().signal;

  await expect(getSubscriptionState(signal)).resolves.toEqual({ kept, snapshots: [] });
  expect(read).toHaveBeenCalledExactlyOnceWith('/v1/agent/subscription-logins', { signal });
});

it('gets the quota and sign-ins in a single request when both are available', async () => {
  const snapshot: SubscriptionSnapshot = {
    runtime: 'codex',
    account_label: null,
    plan_tier: 'Plus',
    updated_at: '2026-12-24T14:05:00Z',
    windows: [
      { id: 'weekly', label: 'Weekly', resets_at: null, status: 'allowed', used_percent: 42 },
    ],
  };
  const response = { kept, snapshots: [snapshot] };
  const read = vi.spyOn(client, 'fetchWithAuth').mockResolvedValue(Response.json(response));

  await expect(getSubscriptionState()).resolves.toEqual(response);
  expect(read).toHaveBeenCalledOnce();
});
