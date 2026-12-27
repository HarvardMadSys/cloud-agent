import { useQuery, skipToken } from '@tanstack/react-query';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { keptRead } from '@/lib/query/keptRead';
import { getSubscriptionState, type SubscriptionState } from '@/lib/api/subscriptionLogins';

const KEY = 'subscription-state';
export const subscriptionState = keptRead(KEY, (signal) => getSubscriptionState(signal));

/** Observe the account's last read. The sidebar never polls a provider or starts a second read. */
export function useLastSubscriptions(account: string | undefined) {
  const { data, isError } = useQuery<SubscriptionState>(
    { queryKey: [KEY, account], queryFn: skipToken },
    appQueryClient,
  );
  return account && !isError ? data : undefined;
}
