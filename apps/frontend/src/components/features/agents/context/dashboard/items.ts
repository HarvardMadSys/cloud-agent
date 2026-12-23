// The stored items of a request, by identity and by size.

import type { CompositionEntryApi } from '@/lib/api/agents';

export function itemKey(entry: CompositionEntryApi): string {
  return entry.event_id !== null ? `e${entry.event_id}` : `p${entry.job_id}`;
}

/** The items listed as the largest, and the fewest a request must carry for the list to say more
 * than its table. */
const LARGEST_ITEMS = 5;

export function largestItems(entries: readonly CompositionEntryApi[]): CompositionEntryApi[] {
  if (entries.length <= LARGEST_ITEMS) return [];
  return entries
    .filter((entry) => entry.tokens > 0)
    .sort((a, b) => b.tokens - a.tokens)
    .slice(0, LARGEST_ITEMS);
}
