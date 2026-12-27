'use client';

import { PartWaiting } from '@/components/ui/PartWaiting';
import type { KeptSignIn, SubscriptionSnapshot } from '@/lib/api/subscriptionLogins';
import { onDemand } from '@/lib/onDemand';
import { useLastSubscriptions } from '../subscriptionState';

export interface QuotaItem {
  login: KeptSignIn;
  snapshot: SubscriptionSnapshot;
}

/** Only saved accounts can be used by the next task. Other snapshots belong in task history. */
export function SubscriptionDock({
  account,
  variant,
}: {
  account?: string;
  variant: 'sidebar' | 'header';
}) {
  const state = useLastSubscriptions(account);
  if (variant !== 'sidebar' || !state?.kept.length) return null;
  const items = state.kept.flatMap((login) => {
    const snapshot = state.snapshots.find((s) => s.runtime === login.runtime);
    return snapshot?.windows.length ? [{ login, snapshot }] : [];
  });
  return items.length ? <QuotaButton key={account} items={items} /> : null;
}

// Most accounts have no saved quota. Download the details only once there is a window to show.
const QuotaButton = onDemand<{ items: QuotaItem[] }>(
  () => import('./QuotaButton').then((module) => module.QuotaButton),
  (_, waiting) => (waiting.failed ? <PartWaiting {...waiting} /> : null),
);
