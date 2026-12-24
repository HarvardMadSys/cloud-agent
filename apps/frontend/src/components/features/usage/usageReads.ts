// What the Usage page reads. It shows the last answer the account got at once and reads again
// behind it. Opening the account menu reads the first answers ahead (`usePreloadedUsage.ts`).

import {
  getContextInsights,
  getOwnerContainers,
  getOwnerResources,
  getOwnerTokens,
  type UsageRangePreset,
} from '@/lib/api/ownerUsage';
import { keptRead } from '@/lib/query/keptRead';
import { NO_FILTERS } from './contextInsightsPresent';

/** How many rows a list of the page starts with. */
export const CONTAINERS_PAGE = 50;
export const INSIGHTS_PAGE = 25;
/** The range the page opens with. */
export const FIRST_USAGE_RANGE: UsageRangePreset = '7d';
export const usageContainers = keptRead('usage-containers', () =>
  getOwnerContainers({ limit: CONTAINERS_PAGE }),
);
export const usageTokens = keptRead('usage-tokens', (signal, range: UsageRangePreset) =>
  getOwnerTokens(range, signal),
);
export const usageResources = keptRead('usage-resources', (signal, range: UsageRangePreset) =>
  getOwnerResources(range, signal),
);
/** The first page of a range as the section opens: the newest first, nothing filtered. */
export const usageInsights = keptRead('usage-insights', (signal, range: UsageRangePreset) =>
  getContextInsights({ range, sort: 'recent', filters: NO_FILTERS, limit: INSIGHTS_PAGE, signal }),
);

/** Reads what the page opens on and is not kept yet, the heaviest read last. */
export function preloadUsage(account: string): void {
  void usageContainers.preload(account);
  void usageTokens.preload(account, FIRST_USAGE_RANGE);
  void usageResources.preload(account, FIRST_USAGE_RANGE);
  void usageInsights.preload(account, FIRST_USAGE_RANGE);
}
