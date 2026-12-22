// One request's token ledger: the measured system prompt and tool schemas, what the platform
// wrapped the prompts in, and the stored items. The window card and the browser both draw it, so
// they add up to the same estimate. Every number is an estimate from characters; the provider's
// reported input is never added to them.

import type { CompositionCategoryApi, RequestCompositionApi } from '@/lib/api/agents';

/** A stored category, with the platform's wrapping counted in it. */
export interface LedgerCategory extends CompositionCategoryApi {
  /** Of `tokens`, the platform's wrapping: sizes only, no items. */
  platform: number;
}

export interface RequestLedger {
  /** Every part with a size, in the browser's order (measured prefix last): what a bar draws. */
  parts: { key: string; tokens: number }[];
  categories: LedgerCategory[];
  estimate: number;
  /** Whether the request meter measured the system prompt and tool schemas. */
  prefixMeasured: boolean;
}

/** The reconstruction's category each part of the platform's wrapping counts in. */
const PLATFORM_CATEGORY = { inject: 'injected', skill: 'skills' } as const;

const ORDER = [
  'compaction_summary',
  'injected',
  'skills',
  'user_messages',
  'assistant',
  'reasoning',
  'tool_calls',
  'tool_results',
];

function rank(key: string): number {
  const at = ORDER.indexOf(key);
  return at < 0 ? ORDER.length : at;
}

export function requestLedger(composition: RequestCompositionApi): RequestLedger {
  const categories: LedgerCategory[] = composition.reconstructed.categories.map((category) => ({
    ...category,
    platform: 0,
  }));
  for (const part of composition.platform ?? []) {
    if (part.tokens <= 0) continue;
    const key = PLATFORM_CATEGORY[part.key];
    const known = categories.find((category) => category.key === key);
    if (known) {
      known.tokens += part.tokens;
      known.platform += part.tokens;
    } else {
      categories.push({
        key,
        entries: 0,
        chars: 0,
        tokens: part.tokens,
        truncated_entries: 0,
        platform: part.tokens,
      });
    }
  }
  categories.sort((a, b) => rank(a.key) - rank(b.key));
  const prefix = composition.prefix ?? null;
  const measured: RequestLedger['parts'] = [];
  if (prefix) {
    measured.push({ key: 'system_prompt', tokens: prefix.system_tokens });
    measured.push({ key: 'tool_schemas', tokens: prefix.tool_tokens });
  }
  const parts = [...categories.map(({ key, tokens }) => ({ key, tokens })), ...measured].filter(
    (part) => part.tokens > 0,
  );
  return {
    parts,
    categories,
    estimate: parts.reduce((sum, part) => sum + part.tokens, 0),
    prefixMeasured: prefix !== null,
  };
}
