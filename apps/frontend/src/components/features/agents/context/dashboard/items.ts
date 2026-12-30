// The items a request carried, by identity and by size.

import type { CompositionEntryApi } from '@/lib/api/agents';

export function itemKey({ span_id, side, job_id }: CompositionEntryApi): string {
  return span_id === null ? job_id : `${span_id}:${side}`;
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
